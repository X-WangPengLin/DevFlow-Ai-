from contextlib import nullcontext
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from devflow_rag import diagnosis, diagnosis_cases, knowledge
from devflow_rag.main import app


def test_diagnosis_requires_matching_evidence_and_does_not_search_raw_input(monkeypatch):
    session = SimpleNamespace(get=lambda *_: object())
    monkeypatch.setattr(knowledge, "SessionLocal", lambda: nullcontext(session))
    queries = []

    def search(base_id, query, **options):
        queries.append((base_id, query, options))
        return [
            {"filename": "unrelated.md", "excerpt": "Kubernetes deployment", "score": 1},
            {"filename": "lifecycle.md", "excerpt": "CrashLoopBackOff indicates repeated crashes.", "score": 1},
        ]

    monkeypatch.setattr(knowledge, "search", search)
    path = "/api/knowledge-bases/1/diagnosis"
    response = TestClient(app).post(path, json={"observation": "\nprivate marker CrashLoopBackOff\nHTTP 502"})
    assert response.status_code == 200
    result = response.json()
    assert result["observed_signals"] == [
        {"symptom": "CrashLoopBackOff", "line": 2}, {"symptom": "HTTP 502", "line": 3},
    ]
    assert result["without_evidence"] == ["HTTP 502"]
    assert result["hypotheses"][0]["evidence_number"] == result["evidence"][0]["number"]
    assert result["evidence"][0]["filename"] == "lifecycle.md"
    assert all("private marker" not in query for _, query, _ in queries)
    assert "private marker" not in response.text
    queries.clear()
    assert diagnosis.diagnose(1, "无明确错误信息")["status"] == "insufficient_evidence"
    assert not queries


def test_case_appends_report_and_rejects_stale_followup(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'cases.db'}")
    for table in (knowledge.KnowledgeBase.__table__, diagnosis_cases.DiagnosisCase.__table__,
                  diagnosis_cases.DiagnosisRun.__table__):
        table.create(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as session:
        session.add(knowledge.KnowledgeBase(id=1, name="Test"))
    monkeypatch.setattr(diagnosis_cases, "SessionLocal", sessions)
    monkeypatch.setattr(knowledge, "search", lambda *_args, **_kwargs: [])
    client = TestClient(app)
    created = client.post("/api/knowledge-bases/1/diagnosis-cases", json={
        "title": "Test case", "observation": "Raw marker CrashLoopBackOff",
    })
    assert created.status_code == 201
    assert "Raw marker" not in created.text
    case_id = created.json()["id"]
    path = f"/api/diagnosis-cases/{case_id}"
    body = {"expected_revision": 1, "observation": "HTTP 502"}
    assert client.post(f"{path}/runs", json=body).status_code == 201
    assert client.post(f"{path}/runs", json=body).status_code == 409
    runs = client.get(path).json()["runs"]
    assert [run["revision"] for run in runs] == [2, 1]
    assert runs[1]["report"]["observed_signals"] == [
        {"symptom": "CrashLoopBackOff", "line": 1, "observed_in": 1},
    ]
    assert runs[0]["report"]["observed_signals"] == [
        {"symptom": "CrashLoopBackOff", "line": 1, "observed_in": 1},
        {"symptom": "HTTP 502", "line": 1, "observed_in": 2},
    ]
    response = client.post(f"{path}/runs", json={
        "expected_revision": 2, "observation": "No CrashLoopBackOff",
    })
    assert response.status_code == 201
    assert [s["symptom"] for s in response.json()["runs"][0]["report"]["observed_signals"]] == ["HTTP 502"]
    assert client.get(path).json()["runs"][-1] == runs[-1]
