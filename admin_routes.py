from __future__ import annotations

import os
import secrets
import time
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel

from excel_store import (
    FAQ_FILE,
    WRITE_LOCK,
    clean_payload,
    delete_user_question,
    get_faqs_cached,
    load_user_questions,
    next_faq_id,
    validate_faq,
    write_faqs,
)
from retrieval import normalize_text


ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")
SESSION_COOKIE = "hightech_admin_session"
SESSION_COOKIE_NAME = SESSION_COOKIE
SESSION_TTL_SECONDS = 8 * 60 * 60
ADMIN_SESSIONS: dict[str, float] = {}

router = APIRouter()


class LoginPayload(BaseModel):
    username: str
    password: str


class FaqPayload(BaseModel):
    faq_id: Optional[str] = None
    category: Optional[str] = None
    question: Optional[str] = None
    answer: Optional[str] = None
    tags: Optional[str] = None
    language: Optional[str] = None
    document_type: Optional[str] = None
    source: Optional[str] = None


def get_session_token(request: Request) -> str:
    return request.cookies.get(SESSION_COOKIE_NAME, "")


def require_admin(request: Request) -> None:
    token = get_session_token(request)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Connexion admin requise.")
    expires_at = ADMIN_SESSIONS.get(token, 0)
    if expires_at < time.time():
        ADMIN_SESSIONS.pop(token, None)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expirée.")
    ADMIN_SESSIONS[token] = time.time() + SESSION_TTL_SECONDS


@router.get("/api/admin/me")
async def admin_me(request: Request):
    require_admin(request)
    return {"authenticated": True, "username": ADMIN_USERNAME}


@router.post("/api/admin/login")
async def admin_login(payload: LoginPayload, response: Response):
    username_ok = secrets.compare_digest(payload.username.strip(), ADMIN_USERNAME)
    password_ok = secrets.compare_digest(payload.password, ADMIN_PASSWORD)
    if not username_ok or not password_ok:
        raise HTTPException(status_code=401, detail="Identifiants admin invalides.")
    token = secrets.token_urlsafe(32)
    ADMIN_SESSIONS[token] = time.time() + SESSION_TTL_SECONDS
    response.set_cookie(
        SESSION_COOKIE_NAME, token,
        httponly=True, samesite="lax",
        max_age=SESSION_TTL_SECONDS, path="/",
    )
    return {"authenticated": True, "username": ADMIN_USERNAME}


@router.post("/api/admin/logout")
async def admin_logout(request: Request, response: Response):
    token = get_session_token(request)
    if token:
        ADMIN_SESSIONS.pop(token, None)
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return {"authenticated": False}


@router.get("/api/categories")
async def get_categories(request: Request):
    require_admin(request)
    _, faqs = get_faqs_cached()
    categories = sorted({f.get("category", "").strip() for f in faqs if f.get("category", "").strip()})
    return {"items": categories}


@router.get("/api/faqs")
async def get_faqs(request: Request, q: str = "", category: str = ""):
    require_admin(request)
    _, faqs = get_faqs_cached()
    if q:
        q_norm = normalize_text(q)
        faqs = [
            f for f in faqs
            if q_norm in normalize_text(f"{f.get('question', '')} {f.get('answer', '')} {f.get('tags', '')}")
        ]
    if category:
        faqs = [f for f in faqs if f.get("category") == category]
    return {"items": faqs, "count": len(faqs)}


@router.post("/api/faqs", status_code=201)
async def create_faq(request: Request, payload: FaqPayload):
    require_admin(request)
    with WRITE_LOCK:
        headers, faqs = get_faqs_cached()
        item = clean_payload(payload.model_dump(exclude_none=True))
        item["faq_id"] = next_faq_id(faqs)
        errors = validate_faq(item)
        if errors:
            raise HTTPException(status_code=400, detail=errors)
        faqs.append(item)
        write_faqs(FAQ_FILE, headers, faqs)
    print(f"[ADMIN] FAQ créée   : #{item['faq_id']} {item.get('question', '')!r}")
    return {"item": item}


@router.put("/api/faqs/{faq_id}")
async def update_faq(faq_id: str, request: Request, payload: FaqPayload):
    require_admin(request)
    with WRITE_LOCK:
        headers, faqs = get_faqs_cached()
        for index, faq in enumerate(faqs):
            if faq.get("faq_id") == faq_id:
                item = clean_payload(payload.model_dump(exclude_none=True), existing=faq)
                item["faq_id"] = faq_id
                errors = validate_faq(item)
                if errors:
                    raise HTTPException(status_code=400, detail=errors)
                faqs[index] = item
                write_faqs(FAQ_FILE, headers, faqs)
                print(f"[ADMIN] FAQ modifiée : #{faq_id} {item.get('question', '')!r}")
                return {"item": item}
    raise HTTPException(status_code=404, detail="FAQ introuvable.")


@router.delete("/api/faqs/{faq_id}")
async def delete_faq(faq_id: str, request: Request):
    require_admin(request)
    with WRITE_LOCK:
        headers, faqs = get_faqs_cached()
        kept = [f for f in faqs if f.get("faq_id") != faq_id]
        if len(kept) == len(faqs):
            raise HTTPException(status_code=404, detail="FAQ introuvable.")
        write_faqs(FAQ_FILE, headers, kept)
    print(f"[ADMIN] FAQ supprimée : #{faq_id}")
    return {"deleted": faq_id}


@router.get("/api/user-questions")
async def get_user_questions(request: Request):
    require_admin(request)
    items = load_user_questions()
    return {"items": items, "count": len(items)}


@router.delete("/api/user-questions/{question_id}")
async def delete_user_question_route(question_id: str, request: Request):
    require_admin(request)
    if not delete_user_question(question_id):
        raise HTTPException(status_code=404, detail="Question utilisateur introuvable.")
    return {"deleted": question_id}
