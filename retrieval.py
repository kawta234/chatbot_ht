from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import logging
import math
import os
import re
import threading
import unicodedata

from excel_store import DEFAULT_LANGUAGE, FAQ_FILE, get_faqs_cached
import vector_store

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    SentenceTransformer = None


BM25_QUESTION_WEIGHT = 4
DEBUG_SEARCH = os.environ.get("DEBUG_SEARCH", "1").lower() not in {"0", "false", "no", "off"}
SEMANTIC_SEARCH_ENABLED = os.environ.get("SEMANTIC_SEARCH", "1").lower() not in {"0", "false", "no", "off"}
SEMANTIC_MODEL_NAME = os.environ.get("SEMANTIC_MODEL_NAME", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
SEMANTIC_LOCAL_ONLY = os.environ.get("SEMANTIC_LOCAL_ONLY", "1").lower() not in {"0", "false", "no", "off"}
SEMANTIC_QUERY_TAGS_ENABLED = os.environ.get("SEMANTIC_QUERY_TAGS", "1").lower() not in {"0", "false", "no", "off"}
SEMANTIC_QUERY_TAG_LIMIT = int(os.environ.get("SEMANTIC_QUERY_TAG_LIMIT", "3"))
SEMANTIC_QUERY_TAG_MIN_SCORE = float(os.environ.get("SEMANTIC_QUERY_TAG_MIN_SCORE", "0.45"))
SEMANTIC_QUERY_TAG_STRONG_MIN_SCORE = float(os.environ.get("SEMANTIC_QUERY_TAG_STRONG_MIN_SCORE", "0.70"))
SEMANTIC_TAG_LABEL_WEIGHT = float(os.environ.get("SEMANTIC_TAG_LABEL_WEIGHT", "0.65"))
SEMANTIC_TAG_CONTEXT_WEIGHT = float(os.environ.get("SEMANTIC_TAG_CONTEXT_WEIGHT", "0.35"))
SEMANTIC_TEXT_VERSION = "question-multilingual-v1"
SEMANTIC_TAG_TEXT_VERSION = "tag-question-context-v1"
RRF_CANDIDATE_LIMIT = int(os.environ.get("RRF_CANDIDATE_LIMIT", "15"))
RRF_K = int(os.environ.get("RRF_K", "10"))
FALLBACK_ANSWER = (
    "Je n'ai pas cette information pour le moment. "
    "Je vous invite à contacter directement l'École High-Tech pour obtenir plus de détails."
)

FALLBACK_ANSWERS = {
    "fr": FALLBACK_ANSWER,
    "en": (
        "I do not have this information in English yet. "
        "Please contact Ecole High-Tech directly for more details."
    ),
    "ar": "لا أتوفر على هذه المعلومة باللغة العربية حاليا. يرجى التواصل مباشرة مع مدرسة High-Tech للمزيد من التفاصيل.",
}
MISSING_TRANSLATION_ANSWERS = {
    "en": (
        "I found the matching FAQ, but the English answer is not available yet. "
        "Please add answer_en in the FAQ back office or contact Ecole High-Tech directly."
    ),
    "ar": "وجدت السؤال المناسب، لكن الإجابة العربية غير متوفرة حاليا. يرجى إضافة answer_ar في إدارة الأسئلة أو التواصل مباشرة مع مدرسة High-Tech.",
}

FR_STOPWORDS = {
    "l", "d", "j", "n", "m", "s", "y", "c", "qu",
    "le", "la", "les", "de", "du", "des", "un", "une",
    "et", "en", "est", "a", "au", "aux", "pour", "sur",
    "qui", "que", "quoi", "quel", "quelle", "quels", "quelles",
    "comment", "quand", "ou", "ce", "cet", "cette", "ces",
    "combien", "dans", "je", "veux", "savoir", "vous", "avez", "avoir",
    "proposez", "proposer", "proposes", "donner", "donnez",
}
EN_STOPWORDS = {
    "a", "an", "the", "of", "to", "in", "on", "at", "for", "from",
    "with", "about", "how", "what", "where", "when", "why", "who", "which",
    "is", "are", "am", "be", "do", "does", "can", "could", "would",
    "should", "please", "me", "my", "your",
}
AR_STOPWORDS = {
    "ما", "هو", "هي", "هل", "من", "في", "على", "عن", "الى", "إلى",
    "ب", "ل", "و", "او", "أو", "هذا", "هذه", "ذلك", "تلك",
}
QUERY_NOISE_TERMS = {"ecole", "high", "tech", "hightech"}
BROAD_QUERY_MATCH_LIMIT = int(os.environ.get("BROAD_QUERY_MATCH_LIMIT", "3"))
BROAD_QUERY_ROOT_LOOKAHEAD = int(os.environ.get("BROAD_QUERY_ROOT_LOOKAHEAD", "8"))
TOP_MATCH_VALIDATION_LIMIT = int(os.environ.get("TOP_MATCH_VALIDATION_LIMIT", "3"))
YEAR_FILTER_MIN_CANDIDATES = int(os.environ.get("YEAR_FILTER_MIN_CANDIDATES", "3"))


@dataclass(frozen=True)
class BroadQueryPolicy:
    min_root_count: int
    min_root_ratio: float
    min_distinct_details: int
    max_top_score_gap: float
    max_single_winner_score: float
    min_specific_query_terms: int
    specific_candidate_coverage_min: float
    specific_candidate_confidence_min: float


BroadQueryDecision = tuple[bool, str | None]


DATA_DRIVEN_BROAD_QUERY_POLICY = BroadQueryPolicy(
    min_root_count=int(os.environ.get("BROAD_QUERY_ROOT_MIN_COUNT", "3")),
    min_root_ratio=float(os.environ.get("BROAD_QUERY_ROOT_MIN_RATIO", "0.50")),
    min_distinct_details=int(os.environ.get("BROAD_QUERY_MIN_DISTINCT_DETAILS", "2")),
    max_top_score_gap=float(os.environ.get("BROAD_QUERY_MAX_TOP_SCORE_GAP", "0.20")),
    max_single_winner_score=float(os.environ.get("BROAD_QUERY_MAX_SINGLE_WINNER_SCORE", "0.92")),
    min_specific_query_terms=int(os.environ.get("BROAD_QUERY_MIN_SPECIFIC_TERMS", "2")),
    specific_candidate_coverage_min=float(os.environ.get("BROAD_QUERY_SPECIFIC_COVERAGE_MIN", "0.60")),
    specific_candidate_confidence_min=float(os.environ.get("BROAD_QUERY_SPECIFIC_CONFIDENCE_MIN", "0.60")),
)


@dataclass(frozen=True)
class ConfidencePolicy:
    min_confidence: float
    rrf_weight: float
    semantic_weight: float
    lexical_weight: float


CONFIDENCE_POLICY = ConfidencePolicy(
    min_confidence=float(os.environ.get("MATCH_CONFIDENCE_MIN", "0.60")),
    rrf_weight=float(os.environ.get("MATCH_CONFIDENCE_RRF_WEIGHT", "0.45")),
    semantic_weight=float(os.environ.get("MATCH_CONFIDENCE_SEMANTIC_WEIGHT", "0.35")),
    lexical_weight=float(os.environ.get("MATCH_CONFIDENCE_LEXICAL_WEIGHT", "0.20")),
)

logger = logging.getLogger(__name__)
CACHE_LOCK = threading.RLock()
_similarity_index_cache: dict[str, object] | None = None
_similarity_index_cache_mtime = 0.0
_semantic_index_cache: dict[str, object] | None = None
_semantic_index_cache_mtime = 0.0
_semantic_tag_label_cache: dict[str, object] | None = None
_semantic_tag_label_cache_mtime = 0.0
_semantic_model: object | None = None
_semantic_model_failed = False


def score_detail_value(details: dict[str, object], name: str) -> float:
    try:
        return float(details.get(name, 0.0))
    except (TypeError, ValueError):
        return 0.0


def weighted_average_score(label_score: float, context_score: float) -> float:
    total_weight = SEMANTIC_TAG_LABEL_WEIGHT + SEMANTIC_TAG_CONTEXT_WEIGHT
    if total_weight <= 0:
        return 0.0
    return (
        (SEMANTIC_TAG_LABEL_WEIGHT * label_score)
        + (SEMANTIC_TAG_CONTEXT_WEIGHT * context_score)
    ) / total_weight


def print_score_debug_block(query: str, faq: dict[str, object]) -> None:
    if not DEBUG_SEARCH:
        return
    details = faq.get("_score_details")
    if not isinstance(details, dict):
        return

    lines = [
        "=" * 80,
        f"QUESTION : {query}",
        f"FAQ      : {faq.get('question', '')}",
        "-" * 80,
    ]
    bm25_query = details.get("bm25_query")
    if isinstance(bm25_query, str) and bm25_query and bm25_query != query:
        lines.append(f"BM25 QUERY     : {bm25_query}")
    if details.get("semantic_active"):
        lines.append("PIPELINE       : bm25_rank + semantic_rank -> rrf_top15")
        lines.append(f"TOP CANDIDATES : {RRF_CANDIDATE_LIMIT}")
        semantic_rank = faq.get("_semantic_rank")
        if semantic_rank:
            lines.append(f"SEMANTIC RANK  : #{semantic_rank}")
    else:
        lines.append("PIPELINE       : bm25_rank -> rrf (bm25 only)")
    bm25_rank = details.get("bm25_rank")
    if bm25_rank:
        lines.append(f"BM25 RANK      : #{int(bm25_rank)}")
    lines.append(f"RRF SCORE      : {score_detail_value(details, 'rrf_score'):.4f}")
    lines.append(f"RRF NORMALIZED : {score_detail_value(details, 'rrf_normalized'):.4f}")
    lines.append(f"BM25 (norm)    : {score_detail_value(details, 'bm25'):.4f}")
    if details.get("semantic_active"):
        lines.append(f"SEMANTIC SCORE : {score_detail_value(details, 'semantic_score'):.4f}")
    else:
        lines.append("SEMANTIC SCORE : disabled")
    lines.append(f"CONFIDENCE     : {score_detail_value(details, 'match_confidence'):.4f}")
    lines.extend([
        "-" * 80,
        f"RANKING SCORE  : {score_detail_value(details, 'final_score'):.4f}",
        "=" * 80,
    ])
    logger.debug("\n".join(lines))


def print_top_matches_debug(query: str, matches: list[dict[str, object]], limit: int = 5) -> None:
    if not DEBUG_SEARCH or not matches:
        return
    lines = [
        "=" * 80,
        f"TOP {min(limit, len(matches))} FAQ POUR : {query}",
        "-" * 80,
    ]
    for index, item in enumerate(matches[:limit], start=1):
        details = item.get("_score_details")
        details = details if isinstance(details, dict) else {}
        semantic_rank = item.get("_semantic_rank") or "-"
        bm25_rank = details.get("bm25_rank") or "-"
        lines.append(
            f"FINAL RANK #{index} | score={float(item.get('score', 0)):.4f} | "
            f"rrf={score_detail_value(details, 'rrf_normalized'):.4f} | "
            f"bm25_rank={bm25_rank} | semantic_rank={semantic_rank} | "
            f"confidence={score_detail_value(details, 'match_confidence'):.4f} | "
            f"reranker=rrf"
        )
        lines.append(f"   FAQ: {item.get('question', '')}")
    lines.append("=" * 80)
    logger.debug("\n".join(lines))

def normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value or "")
    ascii_text = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    ascii_text = ascii_text.lower()
    ascii_text = re.sub(r"[^a-z0-9\u0621-\u064a\u0660-\u0669]+", " ", ascii_text)
    return re.sub(r"\s+", " ", ascii_text).strip()


def canonicalize_token(term: str) -> str:
    if re.fullmatch(r"[\u0600-\u06ff]+", term):
        if term.startswith("ال") and len(term) > 3:
            return term[2:]
        return term
    ordinal = re.fullmatch(r"([1-5])(?:er|ere|eme|e)", term)
    return ordinal.group(1) if ordinal else term


def tokenize_terms(value: str) -> list[str]:
    return [canonicalize_token(term) for term in re.findall(r"[a-z0-9\u0621-\u064a\u0660-\u0669]+", normalize_text(value))]


def tokenize_query_terms(value: str) -> list[str]:
    return [
        term
        for term in tokenize_terms(value)
        if (
            term not in FR_STOPWORDS
            and term not in EN_STOPWORDS
            and term not in AR_STOPWORDS
            and term not in QUERY_NOISE_TERMS
        )
    ]


def tokenize_content_terms(value: str) -> list[str]:
    return [
        term
        for term in tokenize_terms(value)
        if term not in FR_STOPWORDS and term not in EN_STOPWORDS and term not in AR_STOPWORDS
    ]


EN_LANGUAGE_TERMS = {
    "how", "much", "what", "where", "when", "why", "who", "which",
    "can", "does", "do", "is", "are", "was", "were", "the", "for", "with", "about",
    "school", "fees", "fee", "tuition", "registration", "inscription",
    "admission", "apply", "documents", "document", "contact", "phone",
    "whatsapp", "address", "program", "programs", "degree", "degrees",
    "founded", "established",
}
FR_LANGUAGE_TERMS = {
    "frais", "scolarite", "inscription", "admission", "documents",
    "ecole", "formation", "formations", "filiere", "filieres",
    "annee", "cycle", "ingenieur", "telephone", "adresse",
    "reconnu", "reconnue", "etat", "diplome", "diplomes",
}
COST_DIRECT_TERMS = {
    "frais", "scolarite", "prix", "tarif", "budget", "cout", "coute",
    "fee", "fees", "tuition", "cost", "price",
    "رسوم", "مصاريف", "تكلفة", "سعر", "ثمن",
}


def detect_query_language(value: str) -> str:
    if re.search(r"[\u0600-\u06ff]", value or ""):
        return "ar"
    normalized = normalize_text(value)
    terms = set(re.findall(r"[a-z0-9]+", normalized))
    english_hits = len(terms & EN_LANGUAGE_TERMS)
    french_hits = len(terms & FR_LANGUAGE_TERMS)
    has_french_accents = bool(re.search(r"[àâäçéèêëîïôöùûüÿœ]", (value or "").lower()))
    if english_hits > french_hits:
        return "en"
    if french_hits > english_hits or has_french_accents:
        return "fr"
    return DEFAULT_LANGUAGE


def is_cost_query(value: str) -> bool:
    raw_terms = set(tokenize_terms(value))
    terms = set(tokenize_content_terms(value))
    if terms & COST_DIRECT_TERMS:
        return True
    if {"how", "much"} <= raw_terms:
        return True
    if "كم" in terms and terms & {"تبلغ", "رسوم", "مصاريف", "تكلفة", "سعر", "ثمن"}:
        return True
    return False


def fallback_answer_for_language(language: str) -> str:
    return FALLBACK_ANSWERS.get(language, FALLBACK_ANSWER)


def localized_field(faq: dict[str, object], field: str, language: str, *, allow_fallback: bool = True) -> str:
    localized = str(faq.get(f"{field}_{language}", "") or "").strip()
    if localized:
        return localized
    if not allow_fallback:
        return ""
    for fallback_language in [DEFAULT_LANGUAGE, "fr", "en", "ar"]:
        localized = str(faq.get(f"{field}_{fallback_language}", "") or "").strip()
        if localized:
            return localized
    return str(faq.get(field, "") or "").strip()


def localized_answer_for_faq(faq: dict[str, object], language: str) -> tuple[str, str, bool]:
    answer = localized_field(faq, "answer", language, allow_fallback=False)
    if answer:
        return answer, language, False
    if language in MISSING_TRANSLATION_ANSWERS:
        return MISSING_TRANSLATION_ANSWERS[language], language, True
    return localized_field(faq, "answer", DEFAULT_LANGUAGE), DEFAULT_LANGUAGE, False


def semantic_tag_terms(value: str) -> set[str]:
    return set(tokenize_query_terms(value))


def should_use_semantic_query_tag(tag: str, score: float, query_terms: set[str]) -> bool:
    tag_terms = semantic_tag_terms(tag)
    if not tag_terms:
        return False
    return score >= SEMANTIC_QUERY_TAG_STRONG_MIN_SCORE or bool(tag_terms & query_terms)


def unique_text_parts(*values: str) -> list[str]:
    parts: list[str] = []
    seen: set[str] = set()
    for value in values:
        value = (value or "").strip()
        key = normalize_text(value)
        if value and key and key not in seen:
            parts.append(value)
            seen.add(key)
    return parts


def multilingual_field_values(faq: dict[str, str], field: str) -> list[str]:
    return unique_text_parts(
        faq.get(field, ""),
        faq.get(f"{field}_fr", ""),
        faq.get(f"{field}_en", ""),
        faq.get(f"{field}_ar", ""),
    )


def faq_search_text(faq: dict[str, str]) -> str:
    return " ".join([
        *multilingual_field_values(faq, "question"),
        faq.get("tags", ""),
        faq.get("category", ""),
    ])


def faq_document_text(faq: dict[str, str]) -> str:
    questions = multilingual_field_values(faq, "question")
    answers = multilingual_field_values(faq, "answer")
    return " ".join([
        *(questions * BM25_QUESTION_WEIGHT),
        faq.get("tags", ""),
        *answers,
    ])


def faq_semantic_text(faq: dict[str, str]) -> str:
    return ". ".join(multilingual_field_values(faq, "question"))


def faq_index_key(faq: dict[str, str]) -> str:
    return f"{faq.get('faq_id', '')}\0{faq.get('question', '')}"


def compute_idf(documents: dict[str, list[str]], n: int) -> dict[str, float]:
    document_frequency: Counter[str] = Counter()
    for terms in documents.values():
        document_frequency.update(set(terms))
    return {
        term: math.log(1 + (n - freq + 0.5) / (freq + 0.5))
        for term, freq in document_frequency.items()
    }


def build_similarity_index(faqs: list[dict[str, str]]) -> dict[str, object]:
    documents: dict[str, list[str]] = {}
    lengths = []
    for faq in faqs:
        key = faq_index_key(faq)
        terms = tokenize_terms(faq_document_text(faq))
        documents[key] = terms
        lengths.append(len(terms))
    n = max(len(faqs), 1)
    return {
        "documents": documents,
        "idf": compute_idf(documents, n),
        "avg_len": sum(lengths) / len(lengths) if lengths else 1,
    }


def get_similarity_index_cached(faqs: list[dict[str, str]] | None = None) -> dict[str, object]:
    global _similarity_index_cache, _similarity_index_cache_mtime
    mtime = FAQ_FILE.stat().st_mtime
    with CACHE_LOCK:
        if _similarity_index_cache is None or mtime != _similarity_index_cache_mtime:
            if faqs is None:
                _, faqs = get_faqs_cached()
            _similarity_index_cache = build_similarity_index(faqs)
            _similarity_index_cache_mtime = mtime
        return _similarity_index_cache


def semantic_warning(message: str) -> None:
    logger.warning("[SEMANTIC] %s", message)


def get_semantic_model() -> object | None:
    global _semantic_model, _semantic_model_failed
    if not SEMANTIC_SEARCH_ENABLED:
        return None
    if SentenceTransformer is None:
        semantic_warning("disabled: install sentence-transformers to enable semantic search")
        return None
    if _semantic_model_failed:
        return None
    if _semantic_model is not None:
        return _semantic_model
    try:
        _semantic_model = SentenceTransformer(SEMANTIC_MODEL_NAME, local_files_only=SEMANTIC_LOCAL_ONLY)
        if DEBUG_SEARCH:
            logger.info("[SEMANTIC] model loaded: %s", SEMANTIC_MODEL_NAME)
        return _semantic_model
    except Exception as exc:
        _semantic_model_failed = True
        semantic_warning(f"disabled: could not load model {SEMANTIC_MODEL_NAME!r}: {exc}")
        return None


def encode_semantic_texts(model: object, texts: list[str]) -> list[list[float]]:
    embeddings = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return [[float(v) for v in vector] for vector in embeddings]


def split_faq_tags(value: str) -> list[str]:
    tags: list[str] = []
    for raw_tag in re.split(r"[,;|\n]+", value or ""):
        tag = raw_tag.replace("_", " ").strip()
        tag = re.sub(r"\s+", " ", tag)
        if tag:
            tags.append(tag)
    return tags


def build_semantic_tag_vocabulary(faqs: list[dict[str, str]]) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()
    for faq in faqs:
        for tag in split_faq_tags(faq.get("tags", "")):
            key = normalize_text(tag)
            if key and key not in seen:
                tags.append(tag)
                seen.add(key)
    return tags


def build_semantic_tag_items(faqs: list[dict[str, str]]) -> list[dict[str, str]]:
    tag_items: dict[str, dict[str, object]] = {}
    for faq in faqs:
        question = faq.get("question", "").strip()
        for tag in split_faq_tags(faq.get("tags", "")):
            key = normalize_text(tag)
            if not key:
                continue
            item = tag_items.setdefault(key, {"tag": tag, "questions": []})
            questions = item["questions"]
            if question and isinstance(questions, list) and question not in questions:
                questions.append(question)

    items: list[dict[str, str]] = []
    for item in tag_items.values():
        tag = str(item["tag"])
        questions = item["questions"] if isinstance(item["questions"], list) else []
        document_parts = [tag, *[str(question) for question in questions[:8]]]
        items.append({"tag": tag, "document": ". ".join(document_parts)})
    return items


def vector_meta_payload(faqs: list[dict[str, str]], tags: list[str]) -> dict[str, object]:
    return {
        "provider": "sqlite",
        "faq_file": str(FAQ_FILE),
        "faq_mtime": FAQ_FILE.stat().st_mtime,
        "model": SEMANTIC_MODEL_NAME,
        "semantic_text_version": SEMANTIC_TEXT_VERSION,
        "semantic_tag_text_version": SEMANTIC_TAG_TEXT_VERSION,
        "faq_count": len(faqs),
        "tag_count": len(tags),
    }


def vector_faq_items(faqs: list[dict[str, str]]) -> list[dict[str, str]]:
    return [
        {
            "key": faq_index_key(faq),
            "faq_id": faq.get("faq_id", ""),
            "question": faq.get("question", ""),
            "document": faq_semantic_text(faq) or faq.get("question", ""),
        }
        for faq in faqs
    ]


def ensure_vector_db_current(faqs: list[dict[str, str]]) -> bool:
    model = get_semantic_model()
    if model is None:
        return False
    tag_items = build_semantic_tag_items(faqs)
    meta = vector_meta_payload(faqs, [item["tag"] for item in tag_items])
    return vector_store.ensure_current(
        meta,
        vector_faq_items(faqs),
        tag_items,
        lambda texts: encode_semantic_texts(model, texts),
        debug=DEBUG_SEARCH,
    )


def build_semantic_tag_label_index(faqs: list[dict[str, str]]) -> dict[str, object] | None:
    model = get_semantic_model()
    if model is None:
        return None
    tags = build_semantic_tag_vocabulary(faqs)
    try:
        embeddings = encode_semantic_texts(model, tags)
    except Exception as exc:
        semantic_warning(f"disabled: could not encode semantic tag labels: {exc}")
        return None
    return {"tags": tags, "embeddings": embeddings}


def get_semantic_tag_label_index_cached(faqs: list[dict[str, str]]) -> dict[str, object] | None:
    global _semantic_tag_label_cache, _semantic_tag_label_cache_mtime
    mtime = FAQ_FILE.stat().st_mtime
    with CACHE_LOCK:
        if _semantic_tag_label_cache is None or mtime != _semantic_tag_label_cache_mtime:
            _semantic_tag_label_cache = build_semantic_tag_label_index(faqs)
            _semantic_tag_label_cache_mtime = mtime
        return _semantic_tag_label_cache


def extract_query_semantic_tags(
    query: str,
    faqs: list[dict[str, str]],
    query_embedding: list[float],
) -> list[dict[str, object]]:
    if not SEMANTIC_QUERY_TAGS_ENABLED:
        return []

    context_scores: dict[str, float] = {}
    if ensure_vector_db_current(faqs):
        context_matches = vector_store.query_tag_matches(
            query_embedding,
            min_score=0.0,
            limit=max(SEMANTIC_QUERY_TAG_LIMIT * 12, 36),
        )
        context_scores = {
            normalize_text(str(item.get("tag", ""))): float(item.get("score", 0.0))
            for item in context_matches
        }

    tag_label_index = get_semantic_tag_label_index_cached(faqs)
    if not tag_label_index:
        return []

    tags = tag_label_index.get("tags", [])
    embeddings = tag_label_index.get("embeddings", [])
    semantic_tags: list[dict[str, object]] = []
    if not isinstance(tags, list) or not isinstance(embeddings, list):
        return []

    query_terms = set(tokenize_query_terms(query))
    for tag, embedding in zip(tags, embeddings):
        if not isinstance(embedding, list):
            continue
        label_score = max(0.0, vector_store.cosine_from_normalized(query_embedding, embedding))
        context_score = context_scores.get(normalize_text(str(tag)), 0.0)
        score = weighted_average_score(label_score, context_score)
        if (
            score >= SEMANTIC_QUERY_TAG_MIN_SCORE
            and should_use_semantic_query_tag(str(tag), score, query_terms)
        ):
            semantic_tags.append({
                "tag": str(tag),
                "score": round(min(1.0, score), 4),
                "label_score": round(min(1.0, label_score), 4),
                "context_score": round(min(1.0, context_score), 4),
                "match_type": "semantic",
            })

    semantic_tags.sort(key=lambda item: float(item["score"]), reverse=True)
    if semantic_tags:
        best_semantic_score = float(semantic_tags[0]["score"])
        dynamic_cutoff = max(SEMANTIC_QUERY_TAG_MIN_SCORE, best_semantic_score - 0.08)
        semantic_tags = [item for item in semantic_tags if float(item["score"]) >= dynamic_cutoff]

    selected = semantic_tags
    selected.sort(key=lambda item: float(item["score"]), reverse=True)
    selected = selected[:max(SEMANTIC_QUERY_TAG_LIMIT, 0)]
    for rank, item in enumerate(selected, start=1):
        item["rank"] = rank
    return selected


def semantic_query_text(query: str, tags: list[dict[str, object]]) -> str:
    selected_tags = [str(item.get("tag", "")).strip() for item in tags if str(item.get("tag", "")).strip()]
    if not selected_tags:
        return query
    return ". ".join([query, ", ".join(selected_tags)])


def print_semantic_query_tags_debug(query: str, tags: list[dict[str, object]], expanded_query: str) -> None:
    if not DEBUG_SEARCH or not SEMANTIC_QUERY_TAGS_ENABLED:
        return
    lines = [
        "=" * 80,
        "SEMANTIC QUERY TAGS -> BM25 + SEMANTIC",
        f"QUESTION      : {query}",
    ]
    if tags:
        lines.append("TAGS DETECTES :")
        for item in tags:
            lines.append(
                f"  RANK #{int(item.get('rank', 0))} | "
                f"{item['tag']} | score={float(item['score']):.4f} | type={item.get('match_type', 'semantic')}"
            )
    else:
        lines.append("TAGS DETECTES : aucun")
    lines.extend([
        f"BM25 QUERY    : {expanded_query}",
        f"SEMANTIC TEXT : {expanded_query}",
        "=" * 80,
    ])
    logger.debug("\n".join(lines))


def build_query_semantic_context(query: str, faqs: list[dict[str, str]]) -> dict[str, object]:
    context: dict[str, object] = {"tags": [], "expanded_query": query, "raw_embedding": None}
    if not SEMANTIC_QUERY_TAGS_ENABLED:
        return context
    model = get_semantic_model()
    if model is None:
        return context
    try:
        raw_query_embedding = encode_semantic_texts(model, [query])[0]
        query_tags = extract_query_semantic_tags(query, faqs, raw_query_embedding)
        expanded_query = semantic_query_text(query, query_tags)
    except Exception as exc:
        semantic_warning(f"disabled: could not extract query tags: {exc}")
        return context
    print_semantic_query_tags_debug(query, query_tags, expanded_query)
    context["tags"] = query_tags
    context["expanded_query"] = expanded_query
    context["raw_embedding"] = raw_query_embedding
    return context


def build_semantic_index(faqs: list[dict[str, str]]) -> dict[str, object] | None:
    model = get_semantic_model()
    if model is None:
        return None
    keys = [faq_index_key(faq) for faq in faqs]
    texts = [faq_semantic_text(faq) or faq.get("question", "") for faq in faqs]
    try:
        embeddings = encode_semantic_texts(model, texts)
    except Exception as exc:
        semantic_warning(f"disabled: could not encode FAQ embeddings: {exc}")
        return None
    return {"keys": keys, "embeddings": embeddings}


def get_semantic_index_cached(faqs: list[dict[str, str]]) -> dict[str, object] | None:
    global _semantic_index_cache, _semantic_index_cache_mtime
    mtime = FAQ_FILE.stat().st_mtime
    with CACHE_LOCK:
        if _semantic_index_cache is None or mtime != _semantic_index_cache_mtime:
            _semantic_index_cache = build_semantic_index(faqs)
            _semantic_index_cache_mtime = mtime
        return _semantic_index_cache


def semantic_scores_for_query(
    query: str,
    faqs: list[dict[str, str]],
    query_context: dict[str, object] | None = None,
) -> dict[str, float]:
    model = get_semantic_model()
    if model is None:
        return {}
    try:
        if query_context is None:
            query_context = build_query_semantic_context(query, faqs)
        expanded_query = str(query_context.get("expanded_query") or query)
        raw_query_embedding = query_context.get("raw_embedding")
        query_embedding = (
            encode_semantic_texts(model, [expanded_query])[0]
            if expanded_query != query or not isinstance(raw_query_embedding, list)
            else raw_query_embedding
        )
    except Exception as exc:
        semantic_warning(f"disabled: could not encode query embedding: {exc}")
        return {}

    if ensure_vector_db_current(faqs):
        scores = vector_store.query_faq_scores(query_embedding)
        if scores:
            return scores

    index = get_semantic_index_cached(faqs)
    if not index:
        return {}
    scores: dict[str, float] = {}
    for key, embedding in zip(index["keys"], index["embeddings"]):
        score = vector_store.cosine_from_normalized(query_embedding, embedding)
        scores[str(key)] = round(max(0.0, min(1.0, score)), 4)
    return scores


def semantic_status() -> str:
    if not SEMANTIC_SEARCH_ENABLED:
        return "disabled_by_env"
    if SentenceTransformer is None:
        return "missing_dependency"
    if _semantic_model_failed:
        return "model_load_failed"
    return "enabled"


def bm25_raw_score(query_terms: list[str], doc_terms: list[str], idf: dict[str, float], avg_len: float) -> float:
    if not query_terms or not doc_terms:
        return 0.0
    k1, b = 1.4, 0.72
    counts = Counter(doc_terms)
    doc_len = len(doc_terms)
    raw = 0.0
    for term in set(query_terms):
        tf = counts.get(term, 0)
        denom = tf + k1 * (1 - b + b * doc_len / max(avg_len, 1))
        if denom:
            raw += idf.get(term, 0.0) * (tf * (k1 + 1)) / denom
    return raw


def bm25_normalize_raw_score(raw: float, query_terms: list[str], idf: dict[str, float]) -> float:
    max_score = sum(idf.get(term, 0.0) for term in set(query_terms))
    return min(1.0, raw / max_score) if max_score else 0.0


def bm25_normalized_score(query_terms: list[str], doc_terms: list[str], idf: dict[str, float], avg_len: float) -> float:
    if not query_terms or not doc_terms:
        return 0.0
    raw = bm25_raw_score(query_terms, doc_terms, idf, avg_len)
    return bm25_normalize_raw_score(raw, query_terms, idf)


def bm25_retriever_score(query: str, faq: dict[str, str], similarity_index: dict[str, object] | None) -> float:
    if not similarity_index:
        return 0.0
    key = faq_index_key(faq)
    doc_terms = similarity_index["documents"].get(key, [])
    query_terms = tokenize_query_terms(query)
    return bm25_raw_score(query_terms, doc_terms, similarity_index["idf"], float(similarity_index["avg_len"]))


def bm25_scores_for_query(
    query: str,
    faqs: list[dict[str, str]],
    similarity_index: dict[str, object] | None,
) -> dict[str, dict[str, float]]:
    if not similarity_index:
        return {}

    query_terms = tokenize_query_terms(query)
    if not query_terms:
        return {}

    documents = similarity_index["documents"]
    idf = similarity_index["idf"]
    avg_len = float(similarity_index["avg_len"])
    scores: dict[str, dict[str, float]] = {}
    for faq in faqs:
        key = faq_index_key(faq)
        doc_terms = documents.get(key, [])
        raw = bm25_raw_score(query_terms, doc_terms, idf, avg_len)
        if raw > 0:
            scores[key] = {
                "bm25_raw": raw,
                "bm25": bm25_normalize_raw_score(raw, query_terms, idf),
            }
    return scores


def bm25_rank_list(bm25_scores: dict[str, dict[str, float]]) -> list[str]:
    scored = [(key, values.get("bm25_raw", 0.0)) for key, values in bm25_scores.items()]
    scored = [(key, score) for key, score in scored if score > 0]
    scored.sort(key=lambda x: x[1], reverse=True)
    return [key for key, _ in scored]


def semantic_rank_list(semantic_scores: dict[str, float]) -> list[str]:
    return sorted(
        (key for key, score in semantic_scores.items() if score > 0),
        key=lambda key: semantic_scores[key],
        reverse=True,
    )


def rrf_fusion(bm25_ranked: list[str], semantic_ranked: list[str], k: int = RRF_K) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for rank, doc_id in enumerate(bm25_ranked):
        scores[doc_id] = scores.get(doc_id, 0.0) + 1 / (k + rank + 1)
    for rank, doc_id in enumerate(semantic_ranked):
        scores[doc_id] = scores.get(doc_id, 0.0) + 1 / (k + rank + 1)
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)


def rrf_normalize_score(rrf_score: float, retriever_count: int, k: int = RRF_K) -> float:
    retriever_count = max(retriever_count, 1)
    best_possible = retriever_count / (k + 1)
    return min(1.0, rrf_score / best_possible) if best_possible else 0.0


def rrf_fused_candidates(
    query: str,
    faqs: list[dict[str, str]],
    semantic_scores: dict[str, float],
    similarity_index: dict[str, object] | None,
    *,
    limit: int = RRF_CANDIDATE_LIMIT,
) -> tuple[list[dict[str, str]], dict[str, dict[str, float | int]]]:
    faqs_by_key = {faq_index_key(faq): faq for faq in faqs}
    bm25_scores = bm25_scores_for_query(query, faqs, similarity_index)
    bm25_ranked = bm25_rank_list(bm25_scores)
    semantic_ranked = semantic_rank_list(semantic_scores) if semantic_scores else []
    fused = rrf_fusion(bm25_ranked, semantic_ranked, RRF_K)
    bm25_ranks = {key: rank + 1 for rank, key in enumerate(bm25_ranked)}
    semantic_ranks = {key: rank + 1 for rank, key in enumerate(semantic_ranked)}
    retriever_count = 1 + int(bool(semantic_scores))

    context: dict[str, dict[str, float | int]] = {}
    candidates: list[dict[str, str]] = []
    for key, rrf_score in fused:
        faq = faqs_by_key.get(key)
        if faq is None:
            continue
        bm25_values = bm25_scores.get(key, {})
        context[key] = {
            "bm25": bm25_values.get("bm25", 0.0),
            "bm25_raw": bm25_values.get("bm25_raw", 0.0),
            "semantic_score": semantic_scores.get(key, 0.0) if semantic_scores else 0.0,
            "rrf_score": rrf_score,
            "rrf_normalized": rrf_normalize_score(rrf_score, retriever_count),
            "semantic_rank": semantic_ranks.get(key, 0),
            "bm25_rank": bm25_ranks.get(key, 0),
        }
        candidates.append(faq)
        if len(candidates) >= max(limit, 1):
            return candidates, context
    if not candidates:
        return [], {}
    return candidates, context


def extract_year_numbers(value: str) -> list[int]:
    normalized = normalize_text(value)
    years: list[int] = []
    word_years = {
        "premiere": 1, "premier": 1,
        "deuxieme": 2, "troisieme": 3,
        "quatrieme": 4, "cinquieme": 5,
    }
    for match in re.finditer(r"\b([1-5])\s*(?:er|ere|eme|e)?\b", normalized):
        years.append(int(match.group(1)))
    for word, number in word_years.items():
        if re.search(rf"\b{word}\b", normalized):
            years.append(number)
    unique: list[int] = []
    for y in years:
        if y not in unique:
            unique.append(y)
    return unique


def year_match_score(query: str, faq: dict[str, str]) -> float:
    q_years = set(extract_year_numbers(query))
    if not q_years:
        return 0.0
    f_years = set(extract_year_numbers(faq.get("question", "")))
    if not f_years:
        return 0.0
    matches = q_years & f_years
    return len(matches) / len(q_years) if matches else -1.0


def filter_year_conflicts(query: str, candidates: list[dict[str, str]]) -> list[dict[str, str]]:
    query_years = set(extract_year_numbers(query))
    if not query_years:
        return candidates

    filtered: list[dict[str, str]] = []
    for faq in candidates:
        faq_years = set(extract_year_numbers(" ".join([
            faq.get("question", ""),
            faq.get("tags", ""),
            faq.get("category", ""),
        ])))
        if faq_years & query_years:
            filtered.append(faq)
        elif not faq_years:
            filtered.append(faq)

    has_year_match = any(
        set(extract_year_numbers(" ".join([
            faq.get("question", ""),
            faq.get("tags", ""),
            faq.get("category", ""),
        ]))) & query_years
        for faq in filtered
    )
    if not has_year_match:
        return candidates
    if len(filtered) < min(len(candidates), YEAR_FILTER_MIN_CANDIDATES):
        return candidates
    return filtered


def exact_question_match(query: str, faq: dict[str, str]) -> bool:
    query_norm = normalize_text(query)
    return bool(query_norm) and any(
        query_norm == normalize_text(question)
        for question in multilingual_field_values(faq, "question")
    )


def split_category_label(category: object) -> tuple[str, str]:
    parts = re.split(r"\s+(?:-|\u2013)\s+", str(category or ""), maxsplit=1)
    root = parts[0].strip()
    detail = parts[1].strip() if len(parts) > 1 else ""
    return root, detail


def faq_category_root_key(faq: dict[str, object]) -> str:
    root, _ = split_category_label(faq.get("category", ""))
    return normalize_text(root)


def faq_category_detail_key(faq: dict[str, object]) -> str:
    _, detail = split_category_label(faq.get("category", ""))
    return normalize_text(detail)


def match_rank_score(faq: dict[str, object]) -> float:
    try:
        return float(faq.get("_rank_score", faq.get("score", 0.0)))
    except (TypeError, ValueError):
        return 0.0


def dominant_category_root(
    matches: list[dict[str, object]],
    policy: BroadQueryPolicy = DATA_DRIVEN_BROAD_QUERY_POLICY,
) -> tuple[str | None, int, float]:
    roots = [
        faq_category_root_key(faq)
        for faq in matches[:max(BROAD_QUERY_ROOT_LOOKAHEAD, 1)]
        if faq_category_root_key(faq)
    ]
    if not roots:
        return None, 0, 0.0

    root, count = Counter(roots).most_common(1)[0]
    ratio = count / len(roots)
    if count < policy.min_root_count or ratio < policy.min_root_ratio:
        return None, count, ratio
    return root, count, ratio


def category_detail_count(root_key: str, faqs: list[dict[str, str]]) -> int:
    details = {
        faq_category_detail_key(faq)
        for faq in faqs
        if faq_category_root_key(faq) == root_key and faq_category_detail_key(faq)
    }
    return len(details)


def category_detail_frequency(root_key: str, faqs: list[dict[str, str]]) -> Counter[str]:
    return Counter(
        faq_category_detail_key(faq)
        for faq in faqs
        if faq_category_root_key(faq) == root_key and faq_category_detail_key(faq)
    )


def has_single_clear_winner(
    matches: list[dict[str, object]],
    policy: BroadQueryPolicy = DATA_DRIVEN_BROAD_QUERY_POLICY,
) -> bool:
    if not matches:
        return False
    first_score = match_rank_score(matches[0])
    second_score = match_rank_score(matches[1]) if len(matches) > 1 else 0.0
    gap = first_score - second_score
    return first_score >= policy.max_single_winner_score or gap > policy.max_top_score_gap


def has_specific_candidate_signal(
    question: str,
    matches: list[dict[str, object]],
    policy: BroadQueryPolicy = DATA_DRIVEN_BROAD_QUERY_POLICY,
) -> bool:
    if len(tokenize_query_terms(question)) < policy.min_specific_query_terms:
        return False
    for match in matches[:max(TOP_MATCH_VALIDATION_LIMIT, 1)]:
        coverage = raw_lexical_overlap_score(question, match)
        confidence = match_confidence_score(question, match)
        if (
            coverage >= policy.specific_candidate_coverage_min
            and confidence >= policy.specific_candidate_confidence_min
        ):
            return True
    return False


def is_broad_listing_query(
    question: str,
    matches: list[dict[str, object]],
    faqs: list[dict[str, str]],
    policy: BroadQueryPolicy = DATA_DRIVEN_BROAD_QUERY_POLICY,
) -> BroadQueryDecision:
    if not matches or any(exact_question_match(question, faq) for faq in faqs):
        return False, None
    if has_single_clear_winner(matches, policy) or has_specific_candidate_signal(question, matches, policy):
        return False, None

    root_key, _, _ = dominant_category_root(matches, policy)
    if not root_key:
        return False, None
    if category_detail_count(root_key, faqs) < policy.min_distinct_details:
        return False, None
    if query_mentions_category_detail(question, root_key, faqs):
        return False, None
    return True, root_key


def query_mentions_category_detail(question: str, root_key: str, faqs: list[dict[str, str]]) -> bool:
    query_terms = set(tokenize_query_terms(question))
    if not query_terms:
        return False

    root_terms = set(tokenize_query_terms(root_key))
    detail_terms: set[str] = set()
    for faq in faqs:
        if faq_category_root_key(faq) != root_key:
            continue
        category_terms = set(tokenize_query_terms(str(faq.get("category", ""))))
        detail_terms.update(category_terms - root_terms)
    return bool(query_terms & detail_terms)


def select_broad_faqs(
    question: str,
    root_key: str,
    matches: list[dict[str, object]],
    limit: int = BROAD_QUERY_MATCH_LIMIT,
) -> list[dict[str, object]]:
    _, faqs = get_faqs_cached()
    detail_frequency = category_detail_frequency(root_key, faqs)
    root_matches = [
        dict(faq)
        for faq in matches
        if faq_category_root_key(faq) == root_key
    ]
    root_matches.sort(key=match_rank_score, reverse=True)

    selected: list[dict[str, object]] = []
    used_details: set[str] = set()
    for faq in root_matches:
        detail_key = faq_category_detail_key(faq)
        if not detail_key:
            continue
        if detail_key in used_details:
            continue
        selected.append(faq)
        used_details.add(detail_key)
        if len(selected) >= max(limit, 1):
            return selected

    selected_keys = {faq_index_key({key: str(value) for key, value in faq.items()}) for faq in selected}
    remaining_root_faqs = [faq for faq in faqs if faq_category_root_key(faq) == root_key]
    remaining_root_faqs.sort(
        key=lambda faq: detail_frequency.get(faq_category_detail_key(faq), 0),
        reverse=True,
    )
    for faq in remaining_root_faqs:
        if faq_category_root_key(faq) != root_key:
            continue
        key = faq_index_key(faq)
        if key in selected_keys:
            continue
        detail_key = faq_category_detail_key(faq)
        if not detail_key or detail_key in used_details:
            continue
        selected.append(dict(faq))
        selected_keys.add(key)
        used_details.add(detail_key)
        if len(selected) >= max(limit, 1):
            return selected

    for faq in root_matches:
        key = faq_index_key({key: str(value) for key, value in faq.items()})
        if key in selected_keys:
            continue
        selected.append(faq)
        selected_keys.add(key)
        if len(selected) >= max(limit, 1):
            return selected

    for faq in remaining_root_faqs:
        key = faq_index_key(faq)
        if key in selected_keys:
            continue
        selected.append(dict(faq))
        selected_keys.add(key)
        if len(selected) >= max(limit, 1):
            break
    return selected


def build_broad_match_response(
    question: str,
    matches: list[dict[str, object]],
    language: str,
) -> dict[str, object] | None:
    _, faqs = get_faqs_cached()
    is_broad, root_key = is_broad_listing_query(question, matches, faqs)
    if not is_broad or not root_key:
        return None

    selected = select_broad_faqs(question, root_key, matches, BROAD_QUERY_MATCH_LIMIT)
    if len(selected) < 2:
        return None

    suggestions = suggestions_from_matches(selected, limit=BROAD_QUERY_MATCH_LIMIT, language=language)
    return {
        "found": True,
        "answer": "",
        "matched_faq_id": ",".join(str(faq.get("faq_id", "")) for faq in selected),
        "matched_question": " / ".join(localized_field(faq, "question", language) for faq in selected),
        "category": split_category_label(selected[0].get("category", ""))[0],
        "source": "",
        "score": max(float(faq.get("score", 0.0)) for faq in selected),
        "detected_language": language,
        "answer_language": language,
        "translation_missing": False,
        "suggestions": suggestions,
    }


def empty_score_details(final_score: float = 0.0) -> dict[str, float]:
    return {
        "bm25": 0.0,
        "rrf_score": 0.0,
        "rrf_normalized": 0.0,
        "bm25_rank": 0.0,
        "semantic_score": 0.0,
        "semantic_active": 0.0,
        "final_score": final_score,
    }


def compute_score_details(
    query: str,
    faq: dict[str, str],
    similarity_index: dict[str, object] | None = None,
    bm25_score: float | None = None,
    semantic_score: float | None = None,
    rrf_score: float | None = None,
    rrf_normalized: float | None = None,
    bm25_rank: int | None = None,
) -> dict[str, float]:
    query_norm = normalize_text(query)
    question_norm = normalize_text(faq.get("question", ""))
    if not query_norm or not question_norm:
        return empty_score_details()

    bm25 = max(0.0, min(1.0, bm25_score)) if bm25_score is not None else 0.0
    if bm25_score is None and similarity_index:
        key = faq_index_key(faq)
        doc_terms = similarity_index["documents"].get(key, [])
        query_terms = tokenize_query_terms(query)
        bm25 = bm25_normalized_score(query_terms, doc_terms, similarity_index["idf"], float(similarity_index["avg_len"]))

    rrf_active = rrf_score is not None
    rrf_value = max(0.0, rrf_score or 0.0)
    semantic_active = semantic_score is not None
    semantic_value = max(0.0, min(1.0, semantic_score or 0.0))

    if rrf_active:
        retriever_count = 1 + int(semantic_active)
        rrf_normalized_value = (
            max(0.0, min(1.0, rrf_normalized))
            if rrf_normalized is not None
            else rrf_normalize_score(rrf_value, retriever_count)
        )
        weighted = rrf_normalized_value
    else:
        rrf_normalized_value = 0.0
        weighted = bm25

    details = {
        "bm25": round(bm25, 4),
        "rrf_score": round(rrf_value, 4),
        "rrf_normalized": round(rrf_normalized_value, 4),
        "bm25_rank": float(bm25_rank or 0),
        "semantic_score": round(semantic_value, 4),
        "semantic_active": 1.0 if semantic_active else 0.0,
    }
    details["final_score"] = 1.0 if query_norm == question_norm else round(min(1.0, max(weighted, 0.0)), 4)
    return details


def ranked_faqs(query: str, limit: int = 5) -> list[dict[str, object]]:
    _, faqs = get_faqs_cached()
    similarity_index = get_similarity_index_cached(faqs)
    query_context = build_query_semantic_context(query, faqs)
    retrieval_query = str(query_context.get("expanded_query") or query)
    semantic_scores = semantic_scores_for_query(query, faqs, query_context)
    candidate_faqs, rerank_context = rrf_fused_candidates(
        retrieval_query,
        faqs,
        semantic_scores,
        similarity_index,
        limit=max(RRF_CANDIDATE_LIMIT, limit),
    )
    candidate_faqs = filter_year_conflicts(query, candidate_faqs)
    scored = []
    for faq in candidate_faqs:
        key = faq_index_key(faq)
        context = rerank_context.get(key, {})
        semantic_score = context.get("semantic_score") if semantic_scores else None
        bm25_score = context.get("bm25")
        score_details = compute_score_details(
            retrieval_query,
            faq,
            similarity_index,
            bm25_score=bm25_score if isinstance(bm25_score, float) else None,
            semantic_score=semantic_score if isinstance(semantic_score, float) else None,
            rrf_score=float(context.get("rrf_score", 0.0)),
            rrf_normalized=float(context.get("rrf_normalized", 0.0)),
            bm25_rank=int(context.get("bm25_rank", 0)) or None,
        )
        score_details["bm25_query"] = retrieval_query
        rank_score = float(score_details["final_score"])
        scored.append({
            **faq,
            "score": score_details["final_score"],
            "_rank_score": round(rank_score, 4),
            "_score_details": score_details,
            "_semantic_rank": int(context.get("semantic_rank", 0)) or None,
        })
    scored.sort(
        key=lambda item: (
            exact_question_match(query, item),
            float(item["_rank_score"]),
            score_detail_value(item.get("_score_details", {}), "rrf_normalized"),
        ),
        reverse=True,
    )
    return scored[:limit]


def suggestions_from_matches(
    matches: list[dict[str, object]],
    limit: int = 3,
    language: str = DEFAULT_LANGUAGE,
) -> list[dict[str, object]]:
    suggestions = []
    for faq in matches[:limit]:
        answer, answer_language, translation_missing = localized_answer_for_faq(faq, language)
        suggestions.append({
            "faq_id": faq.get("faq_id", ""),
            "question": localized_field(faq, "question", language),
            "answer": answer,
            "answer_language": answer_language,
            "translation_missing": translation_missing,
            "category": faq.get("category", ""),
            "source": faq.get("source", ""),
            "score": faq.get("score", 0),
        })
    return suggestions


def public_faq_suggestions(query: str, limit: int = 3) -> list[dict[str, object]]:
    return suggestions_from_matches(
        ranked_faqs(query, limit=limit),
        limit=limit,
        language=detect_query_language(query),
    )


def warm_caches() -> None:
    _, faqs = get_faqs_cached()
    get_similarity_index_cached(faqs)
    get_semantic_index_cached(faqs)
    get_semantic_tag_label_index_cached(faqs)
    ensure_vector_db_current(faqs)
    logger.info("FAQ caches warmed: %d FAQs", len(faqs))


def raw_lexical_overlap_score(question: str, faq: dict[str, object]) -> float:
    query_terms = set(tokenize_query_terms(question))
    if not query_terms:
        return 0.0
    faq_terms = set(tokenize_terms(faq_document_text({key: str(value) for key, value in faq.items()})))
    return len(query_terms & faq_terms) / len(query_terms)


def match_confidence_score(
    question: str,
    faq: dict[str, object] | None,
    policy: ConfidencePolicy = CONFIDENCE_POLICY,
) -> float:
    if not faq:
        return 0.0
    if exact_question_match(question, faq):
        return 1.0
    if not tokenize_content_terms(question):
        return 0.0

    details = faq.get("_score_details")
    details = details if isinstance(details, dict) else {}
    rrf_score = score_detail_value(details, "rrf_normalized") or score_detail_value(details, "final_score")
    semantic_score = score_detail_value(details, "semantic_score")
    lexical_score = raw_lexical_overlap_score(question, faq)
    total_weight = policy.rrf_weight + policy.semantic_weight + policy.lexical_weight
    if total_weight <= 0:
        return 0.0

    confidence = (
        (policy.rrf_weight * rrf_score)
        + (policy.semantic_weight * semantic_score)
        + (policy.lexical_weight * lexical_score)
    ) / total_weight
    return round(max(0.0, min(1.0, confidence)), 4)


def is_out_of_domain_match(question: str, best: dict[str, object] | None) -> bool:
    if not best:
        return True
    details = best.get("_score_details")
    details = details if isinstance(details, dict) else {}
    confidence = match_confidence_score(question, best)
    details["match_confidence"] = confidence
    best["_score_details"] = details
    return confidence < CONFIDENCE_POLICY.min_confidence


def first_in_domain_match(
    question: str,
    matches: list[dict[str, object]],
    limit: int = TOP_MATCH_VALIDATION_LIMIT,
) -> dict[str, object] | None:
    for match in matches[:max(limit, 1)]:
        if not is_out_of_domain_match(question, match):
            return match
    return None


def attach_match_confidence(question: str, matches: list[dict[str, object]]) -> None:
    for match in matches:
        details = match.get("_score_details")
        details = details if isinstance(details, dict) else {}
        details["match_confidence"] = match_confidence_score(question, match)
        match["_score_details"] = details


def prioritize_match(matches: list[dict[str, object]], selected: dict[str, object]) -> list[dict[str, object]]:
    selected_key = faq_index_key({key: str(value) for key, value in selected.items()})
    return [
        selected,
        *[
            match
            for match in matches
            if faq_index_key({key: str(value) for key, value in match.items()}) != selected_key
        ],
    ]


def build_single_chat_response(question: str) -> dict[str, object]:
    query_language = detect_query_language(question)
    matches = ranked_faqs(question, limit=max(5, BROAD_QUERY_ROOT_LOOKAHEAD))
    best = matches[0] if matches else None
    if not best:
        return {
            "found": False,
            "answer": fallback_answer_for_language(query_language),
            "detected_language": query_language,
            "answer_language": query_language,
            "translation_missing": False,
            "score": 0,
            "suggestions": [],
        }

    attach_match_confidence(question, matches)
    suggestions = suggestions_from_matches(matches, limit=3, language=query_language)
    print_score_debug_block(question, best)
    print_top_matches_debug(question, matches, limit=5)

    broad_response = build_broad_match_response(question, matches, query_language)
    if broad_response is not None:
        return broad_response

    answer_match = first_in_domain_match(question, matches)
    if answer_match is not None:
        answer, answer_language, translation_missing = localized_answer_for_faq(answer_match, query_language)
        answer_suggestions = suggestions_from_matches(
            prioritize_match(matches, answer_match),
            limit=3,
            language=query_language,
        )
        return {
            "found": True,
            "answer": answer,
            "matched_faq_id": answer_match.get("faq_id", ""),
            "matched_question": localized_field(answer_match, "question", query_language),
            "category": answer_match.get("category", ""),
            "source": answer_match.get("source", ""),
            "score": answer_match.get("score", 0),
            "detected_language": query_language,
            "answer_language": answer_language,
            "translation_missing": translation_missing,
            "suggestions": answer_suggestions,
        }
    return {
        "found": False,
        "answer": "",
        "score": best.get("score", 0),
        "detected_language": query_language,
        "answer_language": query_language,
        "translation_missing": False,
        "suggestions": suggestions,
    }


def build_chat_response(question: str) -> dict[str, object]:
    return build_single_chat_response(question)
