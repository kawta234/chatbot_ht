from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
from pathlib import Path
from typing import Callable


BASE_DIR = Path(__file__).resolve().parent
VECTOR_DB_ENABLED = os.environ.get("VECTOR_DB", "1").lower() not in {"0", "false", "no", "off"}
SQLITE_VECTOR_DB_FILE = Path(os.environ.get("SQLITE_VECTOR_DB_FILE", BASE_DIR / "data" / "vector_db.sqlite3"))

logger = logging.getLogger(__name__)


def vector_db_warning(message: str, debug: bool = True) -> None:
    logger.warning("[VECTOR_DB] %s", message)


def vector_id(prefix: str, key: str) -> str:
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
    return f"{prefix}_{digest}"


def cosine_from_normalized(left: list[float], right: list[float]) -> float:
    if not left or not right:
        return 0.0
    return sum(a * b for a, b in zip(left, right))


def sqlite_connect() -> sqlite3.Connection:
    SQLITE_VECTOR_DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(SQLITE_VECTOR_DB_FILE)
    conn.execute("CREATE TABLE IF NOT EXISTS vector_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS faq_vectors (
            id TEXT PRIMARY KEY,
            faq_key TEXT NOT NULL,
            faq_id TEXT,
            question TEXT,
            document TEXT,
            embedding TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tag_vectors (
            id TEXT PRIMARY KEY,
            tag TEXT NOT NULL,
            embedding TEXT NOT NULL
        )
        """
    )
    return conn


def read_meta(conn: sqlite3.Connection) -> dict[str, object]:
    rows = conn.execute("SELECT key, value FROM vector_meta").fetchall()
    meta: dict[str, object] = {}
    for key, value in rows:
        try:
            meta[str(key)] = json.loads(value)
        except (TypeError, json.JSONDecodeError):
            meta[str(key)] = value
    return meta


def write_meta(conn: sqlite3.Connection, payload: dict[str, object]) -> None:
    conn.execute("DELETE FROM vector_meta")
    conn.executemany(
        "INSERT INTO vector_meta(key, value) VALUES (?, ?)",
        [(key, json.dumps(value, ensure_ascii=False)) for key, value in payload.items()],
    )


def is_current(meta: dict[str, object]) -> bool:
    if not VECTOR_DB_ENABLED:
        return False
    try:
        with sqlite_connect() as conn:
            current = read_meta(conn)
            if any(current.get(key) != meta.get(key) for key in meta):
                return False
            faq_count = conn.execute("SELECT COUNT(*) FROM faq_vectors").fetchone()[0]
            tag_count = conn.execute("SELECT COUNT(*) FROM tag_vectors").fetchone()[0]
            return faq_count == int(meta.get("faq_count", -1)) and tag_count == int(meta.get("tag_count", -1))
    except sqlite3.Error as exc:
        vector_db_warning(f"SQLite check failed: {exc}")
        return False


def normalize_tag_items(tags: list[object]) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for item in tags:
        if isinstance(item, dict):
            tag = str(item.get("tag", "")).strip()
            document = str(item.get("document", "")).strip() or tag
        else:
            tag = str(item).strip()
            document = tag
        if tag:
            normalized.append({"tag": tag, "document": document})
    return normalized


def rebuild(
    meta: dict[str, object],
    faq_items: list[dict[str, str]],
    tags: list[object],
    encode_texts: Callable[[list[str]], list[list[float]]],
    *,
    debug: bool = True,
) -> bool:
    if not VECTOR_DB_ENABLED:
        return False
    try:
        tag_items = normalize_tag_items(tags)
        faq_texts = [item["document"] for item in faq_items]
        faq_embeddings = encode_texts(faq_texts) if faq_texts else []
        tag_texts = [item["document"] for item in tag_items]
        tag_embeddings = encode_texts(tag_texts) if tag_texts else []

        with sqlite_connect() as conn:
            conn.execute("DELETE FROM faq_vectors")
            conn.execute("DELETE FROM tag_vectors")
            conn.executemany(
                """
                INSERT INTO faq_vectors(id, faq_key, faq_id, question, document, embedding)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        vector_id("faq", item["key"]),
                        item["key"],
                        item.get("faq_id", ""),
                        item.get("question", ""),
                        item["document"],
                        json.dumps(embedding, separators=(",", ":")),
                    )
                    for item, embedding in zip(faq_items, faq_embeddings)
                ],
            )
            conn.executemany(
                "INSERT INTO tag_vectors(id, tag, embedding) VALUES (?, ?, ?)",
                [
                    (vector_id("tag", item["tag"]), item["tag"], json.dumps(embedding, separators=(",", ":")))
                    for item, embedding in zip(tag_items, tag_embeddings)
                ],
            )
            write_meta(conn, meta)

        if debug:
            logger.info("[VECTOR_DB] SQLite rebuilt: %d FAQ vectors, %d tag vectors", len(faq_items), len(tag_items))
        return True
    except (sqlite3.Error, OSError, TypeError, ValueError) as exc:
        vector_db_warning(f"SQLite rebuild failed: {exc}", debug=debug)
        return False


def ensure_current(
    meta: dict[str, object],
    faq_items: list[dict[str, str]],
    tags: list[object],
    encode_texts: Callable[[list[str]], list[list[float]]],
    *,
    debug: bool = True,
) -> bool:
    if is_current(meta):
        return True
    return rebuild(meta, faq_items, tags, encode_texts, debug=debug)


def load_embedding_json(value: str) -> list[float]:
    try:
        data = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return []
    return [float(item) for item in data] if isinstance(data, list) else []


def query_faq_scores(query_embedding: list[float]) -> dict[str, float]:
    if not VECTOR_DB_ENABLED:
        return {}
    try:
        with sqlite_connect() as conn:
            rows = conn.execute("SELECT faq_key, embedding FROM faq_vectors").fetchall()
    except sqlite3.Error as exc:
        vector_db_warning(f"SQLite FAQ query failed: {exc}")
        return {}

    scores: dict[str, float] = {}
    for key, embedding_json in rows:
        embedding = load_embedding_json(embedding_json)
        score = cosine_from_normalized(query_embedding, embedding)
        scores[str(key)] = round(max(0.0, min(1.0, score)), 4)
    return scores


def query_tag_matches(
    query_embedding: list[float],
    *,
    min_score: float,
    limit: int,
) -> list[dict[str, object]]:
    if not VECTOR_DB_ENABLED:
        return []
    try:
        with sqlite_connect() as conn:
            rows = conn.execute("SELECT tag, embedding FROM tag_vectors").fetchall()
    except sqlite3.Error as exc:
        vector_db_warning(f"SQLite tag query failed: {exc}")
        return []

    matches: list[dict[str, object]] = []
    for tag, embedding_json in rows:
        embedding = load_embedding_json(embedding_json)
        score = cosine_from_normalized(query_embedding, embedding)
        if score >= min_score:
            matches.append({
                "tag": str(tag),
                "score": round(max(0.0, min(1.0, score)), 4),
                "match_type": "semantic",
            })
    matches.sort(key=lambda item: float(item["score"]), reverse=True)
    return matches[:max(limit, 0)]


def status() -> str:
    return "enabled_sqlite" if VECTOR_DB_ENABLED else "disabled_by_env"


def provider_active() -> str:
    return "sqlite"
