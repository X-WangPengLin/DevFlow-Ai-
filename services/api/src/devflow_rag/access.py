"""First-party local identities, opaque sessions and knowledge-base ownership."""
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from threading import BoundedSemaphore
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, SecretStr, Field
from sqlalchemy import text

from devflow_rag.core.config import get_settings
from devflow_rag.core.database import SessionLocal

router = APIRouter(prefix="/api/auth")
COOKIE = "devflow_session"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
USERNAME = re.compile(r"[a-z0-9][a-z0-9_.-]{2,63}")
HASH_SLOTS = BoundedSemaphore(2)


@dataclass(frozen=True)
class Account:
    id: UUID
    username: str
    review_role: str | None

    @property
    def label(self) -> str:
        return f"login:{self.username}"


def password_hash(password: str, salt: bytes | None = None) -> str:
    salt = salt if salt is not None else secrets.token_bytes(16)
    result = hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2)
    return f"{salt.hex()}:{result.hex()}"


def check_origin(request: Request) -> None:
    if request.headers.get("origin") not in get_settings().allowed_origins:
        raise HTTPException(403, "Request origin is not permitted")


def account(request: Request) -> Account | None:
    if get_settings().auth_mode == "demo":
        return None
    token = request.cookies.get(COOKIE, "")
    if TOKEN.fullmatch(token):
        with SessionLocal() as db:
            row = db.execute(text("""
                SELECT a.id,a.username,a.review_role FROM devflow_login_sessions s
                JOIN devflow_accounts a ON a.id=s.account_id
                WHERE s.token_hash=:hash AND s.expires_at>now() AND a.enabled
            """), {"hash": hashlib.sha256(token.encode()).hexdigest()}).mappings().one_or_none()
        if row:
            return Account(**row)
    raise HTTPException(401, "Sign in required")


def ensure_owned(user: Account, base_id: int) -> None:
    with SessionLocal() as db:
        if not 0 < base_id <= 2**31 - 1 or not db.execute(text("""
            SELECT 1 FROM devflow_base_owners WHERE base_id=:base AND account_id=:account
        """), {"base": base_id, "account": user.id}).scalar():
            raise HTTPException(404, "Resource not found")


def authorize(request: Request) -> None:
    """Require ownership for every matched business route carrying a resource identifier."""
    path = request.url.path
    if path in {"/health", "/health/ready"}:
        return
    user = account(request)
    request.state.account = user
    if user is None:
        return
    if request.method not in {"GET", "HEAD"}:
        check_origin(request)
    ids = request.path_params
    if "base_id" in ids:
        if not re.fullmatch(r"[0-9]{1,10}", ids["base_id"]):
            raise HTTPException(404, "Resource not found")
        ensure_owned(user, int(ids["base_id"]))
        return
    if "document_id" in ids or "case_id" in ids:
        statement, identifier = (
            ("SELECT knowledge_base_id FROM documents WHERE id=:id", ids["document_id"])
            if "document_id" in ids else ("SELECT base_id FROM diagnosis_cases WHERE id=:id", ids["case_id"])
        )
        with SessionLocal() as db:
            base_id = db.execute(text(statement), {"id": identifier}).scalar()
        if base_id is None:
            raise HTTPException(404, "Resource not found")
        ensure_owned(user, base_id)
        return
    if path.startswith(("/api/pilot/", "/api/evaluation/")):
        if not user.review_role:
            raise HTTPException(403, "Reviewer role required")
        if path.endswith("/retrieval"):
            value = request.query_params.get("base_id", "")
            if not re.fullmatch(r"[0-9]{1,10}", value):
                raise HTTPException(404, "Resource not found")
            ensure_owned(user, int(value))
        return
    if path not in {"/health/db", "/health/models", "/api/knowledge-bases", "/api/diagnosis-cases",
                    "/api/diagnosis-agent/graph"}:
        raise HTTPException(403, "Resource policy not configured")


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(max_length=64)
    password: SecretStr = Field(max_length=256)


@router.get("/me")
def whoami(request: Request, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    user = account(request)
    return {"mode": "session", "username": user.username, "review_role": user.review_role} if user else {"mode": "demo"}


@router.post("/login")
def login(body: Login, request: Request, response: Response) -> dict:
    settings = get_settings()
    if settings.auth_mode != "session":
        raise HTTPException(404, "Authentication disabled in demo mode")
    check_origin(request)
    name = body.username.lower()
    with SessionLocal() as db:
        row = db.execute(text("""
            SELECT id,password_hash FROM devflow_accounts WHERE username=:name AND enabled
        """), {"name": name}).mappings().one_or_none()
    if not HASH_SLOTS.acquire(blocking=False):
        raise HTTPException(429, "Try again later")
    try:
        salt = bytes.fromhex(row["password_hash"].split(":")[0]) if row else bytes(16)
        actual = password_hash(body.password.get_secret_value(), salt)
    finally:
        HASH_SLOTS.release()
    if not row or not hmac.compare_digest(actual, row["password_hash"]):
        raise HTTPException(401, "Invalid credentials")
    token = secrets.token_urlsafe(32)
    with SessionLocal.begin() as db:
        db.execute(text("DELETE FROM devflow_login_sessions WHERE expires_at<=now()"))
        db.execute(text("""
            INSERT INTO devflow_login_sessions(token_hash,account_id,expires_at)
            VALUES(:hash,:id,now() + :ttl * interval '1 second')
        """), {"hash": hashlib.sha256(token.encode()).hexdigest(), "id": row["id"],
               "ttl": settings.session_ttl_seconds})
    response.set_cookie(COOKIE, token, max_age=settings.session_ttl_seconds, httponly=True,
                        secure=settings.session_cookie_secure, samesite="strict")
    response.headers["Cache-Control"] = "no-store"
    return {"username": name}


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response) -> None:
    check_origin(request)
    token = request.cookies.get(COOKIE, "")
    if TOKEN.fullmatch(token):
        with SessionLocal.begin() as db:
            db.execute(text("DELETE FROM devflow_login_sessions WHERE token_hash=:hash"),
                       {"hash": hashlib.sha256(token.encode()).hexdigest()})
    response.delete_cookie(COOKIE, secure=get_settings().session_cookie_secure, httponly=True, samesite="strict")
    response.headers["Cache-Control"] = "no-store"
