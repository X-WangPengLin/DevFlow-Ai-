from copy import deepcopy
import json
from urllib.error import URLError

import pytest
from fastapi.testclient import TestClient

from devflow_rag import knowledge, query_retrieval, query_rewrite as qr, retrieval_lab
from devflow_rag.main import app


def model(monkeypatch, *, status="expand", terms=(), refs=(), failure=None, raw=None):
    calls = []

    def call(path, payload, *, timeout):
        calls.append((path, payload, timeout))
        if failure:
            raise failure
        content = raw if raw is not None else json.dumps({"status": status, "terms": terms, "reference_ids": refs})
        return {"message": {"content": content}, "prompt_eval_count": 127, "eval_count": 24}

    monkeypatch.setattr(knowledge, "_ollama", call)
    return calls


@pytest.mark.parametrize(("question", "term"), [
    ("k8s Deployment 怎么查？", "Kubernetes"),
    ("k8s Deployment rollout status 怎么用？", "Kubernetes"),
    ("容器反复重启，咋查？", "container restart"),
    ("Kubernetes v1.34 CrashLoopBackOff，怎么查上次退出原因？", "last termination reason"),
    ("确认没有 OOMKilled；容器反复重启，怎么核对？", "container restart"),
])
def test_q03_q04_q05_q07_q08_q09_q11_original_constraints_verbatim(monkeypatch, question, term):
    calls = model(monkeypatch, terms=[term])
    result = qr.rewrite(question)
    assert result["rewritten_query"].splitlines()[0] == question
    assert result["validation_status"] == "valid" and result["appended_terms"] == [term]
    assert result["input_tokens"] == 127 and result["output_tokens"] == 24
    assert len(calls) == 1 and calls[0][1]["format"] == qr.Proposal.model_json_schema()


def test_q06_q10_q22_reference_current_scoped_subject_only(monkeypatch):
    report = {"observation_schema": 2, "observation_states": [
        {"status": "ACTIVE", "subject": {"type": "pod", "name": "web-a", "namespace": "demo"}},
        {"status": "REFUTED", "subject": {"type": "pod", "name": "web-a", "namespace": "prod"}},
    ]}
    before = deepcopy(report)
    subjects = qr.from_report(report)
    calls = model(monkeypatch, refs=["subject-1"])
    result = qr.rewrite("它的上次退出原因怎么查？", tuple(subjects))
    assert result["appended_terms"] == ["pod web-a namespace demo"]
    assert "prod" not in calls[0][1]["messages"][1]["content"]
    assert report == before
    result = qr.rewrite("它在命名空间 ops 怎么定位？", tuple(subjects))
    assert result["fallback_reason"] == "unresolved_reference" and len(calls) == 1


@pytest.mark.parametrize("term", ["OOMKilled", "HTTP 504", "Kubernetes v1.35", "pod api namespace prod", "502"])
def test_q07_q09_q10_q12_unverified_facts_and_partial_code_refused(monkeypatch, term):
    model(monkeypatch, terms=[term])
    result = qr.rewrite("错误码 1502，容器只是反复重启，可能是什么？")
    assert result["fallback_reason"] == "unverified_term" and result["rewritten_query"] is None


def test_q13_ambiguity_never_guesses(monkeypatch):
    calls = model(monkeypatch, status="ambiguous")
    assert qr.rewrite("它还好吗？")["fallback_reason"] == "unresolved_reference"
    assert not calls
    assert qr.rewrite("有问题，怎么查？")["fallback_reason"] == "ambiguous"


@pytest.mark.parametrize(("raw", "expected"), [
    ("{", "invalid_json"),
    ('{"status":"expand","terms":"x","reference_ids":[]}', "invalid_schema"),
    ('{"status":"expand","terms":[],"reference_ids":[],"rationale":"extra"}', "invalid_schema"),
    ("", "empty_output"),
    ('{"status":"expand","terms":[],"reference_ids":[]}', "unchanged"),
])
def test_q14_q17_q18_invalid_empty_unchanged_output(monkeypatch, raw, expected):
    calls = model(monkeypatch, raw=raw)
    result = qr.rewrite("Docker 容器日志咋看？")
    assert result["fallback_reason"] == expected and not result["rewrite_applied"] and len(calls) == 1


@pytest.mark.parametrize(("failure", "reason"), [
    (URLError(TimeoutError()), "timeout"), (URLError(ConnectionRefusedError()), "model_unavailable")
])
def test_q15_q16_single_request_fallback(monkeypatch, failure, reason):
    calls = model(monkeypatch, failure=failure)
    result = qr.rewrite("Docker 容器日志咋看？")
    assert result["fallback_reason"] == reason and len(calls) == 1
    assert result["input_tokens"] is None


def test_q21_input_budget_and_admission(monkeypatch):
    calls = model(monkeypatch)
    assert qr.rewrite("容器" * 1000)["fallback_reason"] == "budget_exhausted"
    with qr.SLOT:
        assert qr.rewrite("Docker 容器日志")["fallback_reason"] == "model_busy"
    assert not calls


def test_q01_legacy_route_leaves_rewrite_off(monkeypatch):
    calls = model(monkeypatch)
    monkeypatch.setattr(retrieval_lab, "compare", lambda *a, **kw: {"stages": {"dense": {}}})
    response = TestClient(app).post("/api/knowledge-bases/1/retrieval-comparison", json={"question": "Docker 日志"})
    assert response.status_code == 200 and set(response.json()["stages"]) == {"dense"}
    assert not calls


def hits(first, last):
    return [{"chunk_id": i, "document_id": 1, "score": 1 / (1 + i), "excerpt": "container logs", "filename": "example"}
            for i in range(first, last)]


def test_q18_rewrite_fallback_runs_original_once(monkeypatch):
    model(monkeypatch, status="unchanged")
    monkeypatch.setattr(retrieval_lab, "load_corpus", lambda *a, **kw: hits(1, 2))
    monkeypatch.setattr(knowledge, "search", lambda *a, **kw: hits(1, 2))
    result = query_retrieval.compare(7, "Docker 容器日志", 3, strategy="union")
    assert result["effective_strategy"] == "original"
    assert result["dense_attempts"] == 1 and set(result["branches"]) == {"original"}


def test_q19_q20_q23_union_ranks_same_scope_and_original_rerank(monkeypatch):
    model(monkeypatch, terms=["container logs"])
    monkeypatch.setattr(retrieval_lab, "load_corpus", lambda *a, **kw: hits(1, 50))
    seen = []

    def search(base, query, *, limit, scope_query, **filters):
        seen.append((base, query, limit, scope_query, filters))
        start = 11 if "\n" in query else 1
        return hits(start, start + limit)

    def rerank(query, pool, limit):
        assert query == "Docker 容器日志咋看？"
        assert len(pool) == limit == 30
        return pool, {"executed": True}

    monkeypatch.setattr(knowledge, "search", search)
    monkeypatch.setattr(query_retrieval.encoder, "rerank", rerank)
    result = query_retrieval.compare(7, "Docker 容器日志咋看？", 5, strategy="union",
                                     cross_encoder=True, product="Docker", product_version="v1")
    assert len(seen) == result["dense_attempts"] == 2
    assert all(base == 7 and scope == "Docker 容器日志咋看？" and filters["product_version"] == "v1"
               for base, _, _, scope, filters in seen)
    candidates = result["paths"]["union"]["dense_candidates"]
    assert len({(r["document_id"], r["chunk_id"]) for r in candidates}) == len(candidates) == 30
    assert any("original_query_rank" in r and "rewritten_query_rank" in r for r in candidates)
    assert len(result["paths"]["union"]["hybrid_cross_encoder"]["hits"]) == 5
