from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import uvicorn

from admin_routes import router as admin_router
from excel_store import FAQ_FILE, get_faqs_cached, log_user_question
from retrieval import (
    CONFIDENCE_POLICY,
    DEBUG_SEARCH,
    RRF_CANDIDATE_LIMIT,
    RRF_K,
    SEMANTIC_LOCAL_ONLY,
    SEMANTIC_MODEL_NAME,
    SEMANTIC_QUERY_TAG_LIMIT,
    SEMANTIC_QUERY_TAG_MIN_SCORE,
    SEMANTIC_QUERY_TAG_STRONG_MIN_SCORE,
    SEMANTIC_QUERY_TAGS_ENABLED,
    build_chat_response,
    semantic_status,
    warm_caches,
)
import vector_store


BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))


def configure_logging() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    project_level = logging.DEBUG if DEBUG_SEARCH else logging.INFO
    logging.getLogger("retrieval").setLevel(project_level)
    logging.getLogger("vector_store").setLevel(project_level)


app = FastAPI(title="High-Tech FAQ API", version="3.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(admin_router)


@app.on_event("startup")
async def startup_warm_caches():
    await asyncio.to_thread(warm_caches)


class ChatPayload(BaseModel):
    question: str


@app.get("/api/health")
async def health():
    _, faqs = get_faqs_cached()
    return {
        "status": "ok",
        "faq_count": len(faqs),
        "faq_file": str(FAQ_FILE),
        "similarity_engine": "bm25-concat-semantic-rrf-parallel-v13",
        "semantic_search": semantic_status(),
        "semantic_model": SEMANTIC_MODEL_NAME,
        "semantic_local_only": SEMANTIC_LOCAL_ONLY,
        "vector_db": vector_store.status(),
        "vector_db_provider": vector_store.provider_active(),
        "sqlite_vector_db_file": str(vector_store.SQLITE_VECTOR_DB_FILE),
        "semantic_query_tags": SEMANTIC_QUERY_TAGS_ENABLED,
        "semantic_query_tag_limit": SEMANTIC_QUERY_TAG_LIMIT,
        "semantic_query_tag_min_score": SEMANTIC_QUERY_TAG_MIN_SCORE,
        "semantic_query_tag_strong_min_score": SEMANTIC_QUERY_TAG_STRONG_MIN_SCORE,
        "rrf_candidate_limit": RRF_CANDIDATE_LIMIT,
        "rrf_k": RRF_K,
        "match_confidence_min": CONFIDENCE_POLICY.min_confidence,
        "match_confidence_rrf_weight": CONFIDENCE_POLICY.rrf_weight,
        "match_confidence_semantic_weight": CONFIDENCE_POLICY.semantic_weight,
        "match_confidence_lexical_weight": CONFIDENCE_POLICY.lexical_weight,
    }


@app.post("/api/chat")
async def chat(payload: ChatPayload):
    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="La question est obligatoire.")
    response = await asyncio.to_thread(build_chat_response, question)
    await asyncio.to_thread(log_user_question, question, response)
    return response


if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="static")


if __name__ == "__main__":
    configure_logging()
    if not FAQ_FILE.exists():
        raise SystemExit(f"FAQ file not found: {FAQ_FILE}")
    print(f"High-Tech FAQ chatbot  ->  http://{HOST}:{PORT}")
    print(f"FAQ Excel file         ->  {FAQ_FILE}")
    print(f"Semantic search        ->  {semantic_status()} ({SEMANTIC_MODEL_NAME})")
    print(f"Semantic local only    ->  {SEMANTIC_LOCAL_ONLY}")
    print(f"Vector DB              ->  {vector_store.status()} ({vector_store.provider_active()})")
    uvicorn.run("server:app", host=HOST, port=PORT, reload=False)
