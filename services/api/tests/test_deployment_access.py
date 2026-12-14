"""D-01 exercises real authentication and resource scoping in a dedicated PostgreSQL."""
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url

from devflow_rag import access, deployment, knowledge
from devflow_rag.core.config import get_settings
from devflow_rag.core.database import SessionLocal, engine
from devflow_rag.main import app

pytestmark = pytest.mark.skipif(not os.getenv("D01_TEST_DATABASE_URL"), reason="requires the D-01 test PostgreSQL")
ORIGIN = {"Origin": "https://testserver"}


@pytest.fixture
def secured(monkeypatch):
    target = make_url(os.environ["D01_TEST_DATABASE_URL"])
    assert engine.url == target and (target.database or "").startswith("d01_") and target.port not in {None, 5433}
    monkeypatch.setenv("AUTH_MODE", "session")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    monkeypatch.setenv("CORS_ORIGINS", ORIGIN["Origin"])
    get_settings.cache_clear()
    try:
        yield
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def register(role=None):
    name = "d01-" + uuid4().hex[:12]
    password = uuid4().hex
    user_id = deployment.create_account(name, password, role)
    client = TestClient(app, base_url="https://testserver")
    login = client.post("/api/auth/login", headers=ORIGIN, json={"username": name, "password": password})
    assert login.status_code == 200 and "HttpOnly" in login.headers["set-cookie"] and "Secure" in login.headers["set-cookie"]
    return name, user_id, client


def test_login_origin_logout_and_database_expiry(secured):
    name, user_id, client = register()
    token = client.cookies.get(access.COOKIE)
    assert client.get("/api/auth/me").json()["username"] == name
    assert client.get("/api/knowledge-bases").headers["cache-control"] == "no-store"
    assert client.post("/api/auth/login", headers=ORIGIN, json={"username": name, "password": "wrong"}).status_code == 401
    assert client.post("/api/knowledge-bases", headers={"Origin": "https://elsewhere.invalid"},
                       json={"name": "untrusted-origin"}).status_code == 403
    secret = "never-echo-this-password"
    bad = client.post("/api/auth/login", headers=ORIGIN, json={"username": name, "password": [secret]})
    assert bad.status_code == 422 and secret not in bad.text
    with SessionLocal.begin() as db:
        stored_hash, = db.execute(text("SELECT token_hash FROM devflow_login_sessions WHERE account_id=:id"),
                                  {"id": user_id}).one()
        assert stored_hash != token and len(stored_hash) == 64
        db.execute(text("UPDATE devflow_login_sessions SET expires_at=now() WHERE account_id=:id"),
                   {"id": user_id})
    assert client.get("/api/auth/me").status_code == 401
    _, _, client = register()
    assert client.post("/api/auth/logout", headers=ORIGIN).status_code == 204
    assert client.get("/api/knowledge-bases").status_code == 401


def test_scope_blocks_indirect_resources_and_disables_legacy_write(secured):
    name, user_id, client = register("owner")
    _, _, other = register()
    base = client.post("/api/knowledge-bases", headers=ORIGIN, json={"name": name}).json()["id"]
    prefix = f"/api/knowledge-bases/{base}"
    doc = str(uuid4())
    with SessionLocal.begin() as db:
        db.execute(text("""INSERT INTO documents(id,knowledge_base_id,filename,stored_path,sha256,status,embedding_model,created_at)
                       VALUES(:id,:base,'internal.md','/not-opened',:sha,'failed','fixture',now())"""),
                   {"id":doc,"base":base,"sha":"0"*64})
    case = client.post(prefix + "/diagnosis-cases", headers=ORIGIN,
                       json={"title": "Synthetic scope case", "observation": "响应偶尔变慢"}).json()["id"]
    initial = client.post(prefix + "/diagnosis-sessions", headers=ORIGIN, json={"observation": "响应偶尔变慢"}).json()
    session = initial["diagnosis_session_id"]
    run = client.post(prefix + "/agent-runs", headers=ORIGIN, json={"observation": "响应偶尔变慢"}).json()
    incident = str(uuid4())
    assert client.get(prefix + "/documents").status_code == 200
    assert [row["id"] for row in client.get("/api/knowledge-bases").json()] == [base]
    assert other.get("/api/knowledge-bases").json() == []
    assert other.get("/api/diagnosis-cases").json() == []
    assert other.get("/api/pilot/questions").status_code == 403
    calls = [
        ("GET", prefix + "/documents", None),
        ("POST", prefix + "/answer", {"question": "测试问答"}),
        ("POST", prefix + "/advanced-answer", {"question": "测试问答",
                                               "profile_id": "0" * 64, "session_id": session}),
        ("GET", f"/api/documents/{doc}/file", None),
        ("GET", f"/api/documents/{doc}/text", None),
        ("GET", f"/api/diagnosis-cases/{case}", None),
        ("POST", prefix + f"/agent-runs/{run['run_id']}/resume", {"version": run["version"]}),
        ("GET", prefix + f"/diagnosis-sessions/{session}/trace", None),
        ("POST", prefix + f"/diagnosis-sessions/{session}/resume", {}),
        ("GET", prefix + "/incidents", None),
        ("POST", prefix + f"/incidents/{incident}/revoke",
         {"expected_version": 1, "actor": "spoof", "reason": "synthetic"}),
    ]
    for method, path, payload in calls:
        assert other.request(method, path, headers=ORIGIN, json=payload).status_code == 404, path
    review = {"question_version": "0"*64, "role": "second", "decision": "approved", "actor": "spoof",
              "reason": "synthetic", "verified": True}
    assert client.post("/api/pilot/questions/test/reviews", headers=ORIGIN, json=review).status_code == 403
    assert client.patch("/api/evaluation/questions/test", headers=ORIGIN, json={"status":"approved"}).status_code == 403
    legacy = knowledge.create_base("legacy-" + name)["id"]
    assert client.get(f"/api/knowledge-bases/{legacy}/documents").status_code == 404


def test_file_input_limits_without_model(secured, monkeypatch):
    name, _, client = register()
    base = client.post("/api/knowledge-bases", headers=ORIGIN, json={"name": name}).json()["id"]
    path = f"/api/knowledge-bases/{base}/documents"
    for filename, data in (
        ("../escape.md", b"# Example"), ("..\\escape.md", b"# Example"),
        ("invalid.pdf", b"wrong header"), ("invalid.md", b"\x00"),
        ("readme.exe", b"not supported"),
    ):
        assert client.post(path, headers=ORIGIN, files={"file": (filename, data)}).status_code == 400
    headers = {**ORIGIN, "Content-Length": str(get_settings().max_upload_bytes + 65537)}
    assert client.post(path, headers=headers, files={"file": ("a.md", b"text")}).status_code == 413


def test_readiness_reports_missing_model(secured, monkeypatch):
    monkeypatch.setattr(knowledge, "model_status", lambda: {"embedding_ready": True, "chat_ready": False})
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        result = client.get("/health/ready")
        assert result.status_code == 503 and result.json()["ollama_models_present"] is False
        assert result.json()["database"] is True


def test_conversation_history_requires_library_owner(secured):
    name, _, client = register()
    _, _, other = register()
    base = client.post("/api/knowledge-bases", headers=ORIGIN, json={"name": name}).json()["id"]
    path = f"/api/knowledge-bases/{base}/diagnosis-sessions"
    created = client.post(path, headers=ORIGIN, json={"observation": "Pod demo/web-a FailedScheduling",
                                                     "retain_conversation": True})
    assert created.status_code == 201
    uri = f"{path}/{created.json()['diagnosis_session_id']}"
    assert client.get(uri).json()["conversation"]["status"] == "pending"
    assert other.get(uri).status_code == 404
    assert other.post(uri + "/context-rewrite", headers=ORIGIN, json={"question": "它怎么样？"}).status_code == 404
