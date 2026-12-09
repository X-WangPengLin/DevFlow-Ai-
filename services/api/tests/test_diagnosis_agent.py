"""G-01 graph orchestration tests. Knowledge/model I/O is doubled unless stated."""

from datetime import datetime, timezone
from time import monotonic
from uuid import UUID

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from devflow_rag import diagnosis, diagnosis_agent as agent, knowledge
from devflow_rag.core.config import Settings
from devflow_rag.main import app

CRASH = "Pod prod/a CrashLoopBackOff"
SCHEDULING = "Pod prod/a FailedScheduling"
DOC = "32aca83f-c4e2-4677-8a09-4568fc793469"
HASH = "a" * 64


def hit(excerpt):
    return {"chunk_id": 42, "document_id": DOC, "filename": "pods.md", "source_url": None, "sha256": HASH,
            "product": "Kubernetes", "product_version": "1.36", "heading": None, "page": None, "excerpt": excerpt,
            "source_start": 3, "source_end": 3 + len(excerpt), "score": .8}


class ReadOnlySession:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def get(self, model, key):
        return object() if key == 1 and model is knowledge.KnowledgeBase else None


@pytest.fixture(autouse=True)
def scoped_base(monkeypatch):
    monkeypatch.setattr(knowledge, "SessionLocal", ReadOnlySession)


@pytest.fixture
def sources(monkeypatch):
    search_calls = []
    excerpt_calls = []

    def search(base, query, limit, *, product, deadline=None):
        search_calls.append((base, query))
        assert base == 1 and limit == 10
        assert deadline is not None and deadline > monotonic()
        if "CrashLoopBackOff" in query:
            assert product == "Kubernetes"
            return [hit("CrashLoopBackOff can follow repeated container restarts.")]
        if "scheduling" in query:
            return [hit("Pod events may report insufficient resources.")]
        return []

    def source_text(doc_id, page, *, base_id):
        assert (doc_id, page, base_id) == (DOC, None, 1)
        excerpt_calls.append(doc_id)
        excerpt = ("Pod events may report insufficient resources." if "scheduling" in search_calls[-1][1]
                   else "CrashLoopBackOff can follow repeated container restarts.")
        return {"text": "xx " + excerpt, "sha256": HASH, "page": None}

    monkeypatch.setattr(knowledge, "search", search)
    monkeypatch.setattr(knowledge, "source_text", source_text)
    return search_calls, excerpt_calls


def test_graph_reports_own_path_and_uses_existing_observation_engine(sources):
    report = agent.run(1, CRASH)
    assert agent.graph.get_graph().nodes and "verify_evidence" in agent.describe_graph()
    assert UUID(report["run_id"]) and report["knowledge_base_id"] == report["turn_id"] == 1
    assert report["termination_reason"] == "evidence_sufficient"
    diagnosis_report = report["diagnosis_report"]
    expected = diagnosis.extract_observations(CRASH, [], 1, datetime.now(timezone.utc))
    assert diagnosis_report["observations"][0]["source_span"] == expected[0]["source_span"]
    assert diagnosis_report["candidate_assessments"][0]["status"] == "background"
    assert diagnosis_report["evidence"][0]["document_id"] == DOC
    assert not report["errors"]
    assert sources[1] == [DOC]
    assert [e["tool_name"] for e in report["trace"] if e["kind"] == "tool"] == [
        "analyze_logs", "search_knowledge", "get_document_evidence"
    ]
    assert [e["execution_order"] for e in report["trace"]] == list(range(1, len(report["trace"]) + 1))
    assert sum(e["kind"] == "node" for e in report["trace"]) == report["steps"]
    assert all(e["elapsed_ms"] >= 0 for e in report["trace"])
    encoded = str(report["trace"])
    assert CRASH not in encoded and "repeated container" not in encoded


def test_refinement_is_bounded_and_preserves_no_evidence(sources):
    report = agent.run(1, "HTTP 502 upstream connection failed")
    assert report["termination_reason"] == "missing_information"
    assert report["retrievals"] == 2 and len({query for _, query in sources[0]}) == 2
    assert "refine_missing_evidence" in {e.get("route_reason") for e in report["trace"]}
    diagnosis_report = report["diagnosis_report"]
    assert diagnosis_report["follow_up"] and not diagnosis_report["hypotheses"] and not diagnosis_report["evidence"]
    assert "verify_evidence" not in {e["node_name"] for e in report["trace"]}


def test_no_active_observation_skips_retrieval(sources):
    report = agent.run(1, "Requests seem slow")
    assert report["termination_reason"] == "missing_information"
    assert report["retrievals"] == 0 and sources == ([], [])


@pytest.mark.parametrize(("setting", "limit", "reason", "tool_count", "retrieval_count"), [
    ("agent_max_steps", 1, "step_budget", 0, 0),
    ("agent_max_tools", 1, "tool_budget", 1, 0),
    ("agent_max_retrievals", 0, "retrieval_budget", 1, 0),
])
def test_budget_prevents_the_next_operation(sources, monkeypatch, setting, limit, reason, tool_count, retrieval_count):
    monkeypatch.setattr(agent, "get_settings", lambda: Settings(**{setting: limit}))
    report = agent.run(1, CRASH)
    assert report["termination_reason"] == reason
    assert report["tools"] == tool_count and report["retrievals"] == retrieval_count
    assert sources == ([], [])
    assert report["steps"] <= report["budget"]["max_steps"]
    assert report["diagnosis_report"]["status"] == "insufficient_evidence"


def test_deadline_prevents_next_tools(sources, monkeypatch):
    moments = iter([0] + [31] * 20)
    monkeypatch.setattr(agent, "monotonic", lambda: next(moments))
    report = agent.run(1, CRASH)
    assert report["termination_reason"] == "time_budget" and report["tools"] == 0
    assert sources == ([], [])


def test_budget_stop_keeps_evidence_already_verified(sources, monkeypatch):
    monkeypatch.setattr(agent, "get_settings", lambda: Settings(agent_max_tools=3))
    report = agent.run(1, CRASH + "\nHTTP 502 upstream connection failed")
    assert report["termination_reason"] == "tool_budget"
    assert len(report["diagnosis_report"]["evidence"]) == 1
    assert report["diagnosis_report"]["without_evidence"] == ["HTTP 502"]
    assert report["retrievals"] == 1


def test_retrieval_error_reports_conservatively(monkeypatch):
    def failed(*args, **kwargs):
        raise SQLAlchemyError("private test connection detail")
    monkeypatch.setattr(knowledge, "search", failed)
    report = agent.run(1, CRASH)
    assert report["termination_reason"] == "retrieval_unavailable"
    assert report["retrievals"] == len(report["errors"]) == 2
    assert "private test" not in str(report)
    assert report["diagnosis_report"]["hypotheses"] == []


def test_bad_reference_does_not_become_evidence(sources, monkeypatch):
    monkeypatch.setattr(knowledge, "source_text", lambda *args, **kwargs: {
        "text": "Different original", "sha256": HASH, "page": None,
    })
    report = agent.run(1, CRASH)
    assert report["diagnosis_report"]["evidence"] == []
    assert any(error["type"] == "source_mismatch" for error in report["errors"])


def test_tools_reject_invalid_parameters_and_names(sources):
    state = {"knowledge_base_id": 1}
    with pytest.raises(ValidationError):
        agent.invoke_tool("search_knowledge", {"query": "help", "limit": 11, "base_id": 2}, state)
    with pytest.raises(agent.ToolFailure, match="unknown_tool"):
        agent.invoke_tool("lookup_incidents", {}, state)
    assert sources == ([], [])


def test_cross_base_document_and_case_scope(monkeypatch, tmp_path):
    class OtherDocument(ReadOnlySession):
        def get(self, model, key):
            if model is knowledge.Document and key == DOC:
                return knowledge.Document(id=DOC, knowledge_base_id=2, stored_path=str(tmp_path / "unreadable.md"))
            return super().get(model, key)
    monkeypatch.setattr(knowledge, "SessionLocal", OtherDocument)
    item = hit("Valid span")
    with pytest.raises(HTTPException) as error:
        agent.invoke_tool("get_document_evidence", {k: item[k] for k in agent.EvidenceInput.model_fields},
                          {"knowledge_base_id": 1})
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        agent.run(1, CRASH, UUID(DOC))
    assert error.value.status_code == 404


def test_shared_a02_subjects_competing_explanations_and_conflict(sources):
    result = agent.run(1, SCHEDULING + ": Insufficient cpu and enough cpu\n"
                       "Pod prod/b FailedScheduling: didn't match Pod's node affinity/selector")
    diagnoses = result["diagnosis_report"]["candidate_assessments"]
    keyed = {(x["supports"][0]["subject"]["name"], x["candidate_id"]): x["status"] for x in diagnoses}
    assert keyed == {("a", "FailedScheduling"): "conflicted", ("b", "FailedScheduling"): "competing",
                     ("b", "node_selector"): "case_supported"}
    assert result["diagnosis_report"]["hypotheses"][0]["candidate_id"] == "node_selector"


def test_http_schema_and_old_diagnosis_remain_separate(monkeypatch):
    client = TestClient(app)
    monkeypatch.setattr(knowledge, "search", lambda *args, **kwargs: [hit("CrashLoopBackOff restart container")])
    old = client.post("/api/knowledge-bases/1/diagnosis", json={"observation": CRASH}).json()
    assert old["status"] == "hypotheses_found" and "trace" not in old
    assert client.post("/api/knowledge-bases/1/diagnosis-agent", json={"observation": "   "}).status_code == 422
    assert client.post("/api/knowledge-bases/9/diagnosis-agent", json={"observation": CRASH}).status_code == 404


def test_agent_http_preserves_original_input_offsets(sources):
    text = "\n  " + CRASH + "  "
    response = TestClient(app).post("/api/knowledge-bases/1/diagnosis-agent", json={"observation": text})
    observed = response.json()["diagnosis_report"]["observations"][0]
    span = observed["source_span"]
    assert span["line"] == 2 and text[span["start"]:span["end"]] == "CrashLoopBackOff"


def proposed(name, **args):
    return {"message": {"tool_calls": [{"function": {"name": name, "arguments": args}}]}}


def test_optional_model_route_real_budget_with_fake_model(sources, monkeypatch):
    monkeypatch.setattr(agent, "get_settings", lambda: Settings(agent_max_chat_calls=1))
    attempts = []

    def model(path, payload, *, timeout):
        attempts.append(path)
        allowed = payload["tools"][0]["function"]["parameters"]["properties"]["query"]["enum"]
        assert set(allowed) <= set(agent.REFINEMENTS.values()) and 0 < timeout <= 5
        assert "HTTP 502 secret" not in str(payload)
        return proposed("search_knowledge", query=allowed[0])

    monkeypatch.setattr(knowledge, "_ollama", model)
    report = agent.run(1, SCHEDULING + "\nHTTP 502 secret")
    assert report["dispatch"] == "model_assisted" and report["chat_calls"] == len(attempts) == 1
    assert report["remaining_budget"]["chat_calls"] == 0


@pytest.mark.parametrize("response", [
    proposed("lookup_incidents", query="follow-up"),
    proposed("search_knowledge", query="forged question"),
    proposed("search_knowledge", query="follow-up", base_id=2),
    {"message": {"tool_calls": "bad response"}},
])
def test_model_rejects_unknown_actions_invalid_params_and_output(response):
    with pytest.raises((ValidationError, agent.ToolFailure)):
        agent.validate_refinement(response, ["follow-up"])


def test_invalid_model_selection_falls_back_to_allowed_refinement(sources, monkeypatch):
    monkeypatch.setattr(agent, "get_settings", lambda: Settings(agent_max_chat_calls=1))
    monkeypatch.setattr(knowledge, "_ollama", lambda *args, **kwargs:
                        proposed("search_knowledge", query="forged text"))
    report = agent.run(1, "HTTP 502 upstream connection failed")
    assert report["dispatch"] == "deterministic"
    assert report["termination_reason"] == "missing_information"
    assert report["errors"] == [{"tool": "choose_refinement", "type": "out_of_scope_query"}]
    assert sources[0][-1] == (1, agent.REFINEMENTS["HTTP 502"])
