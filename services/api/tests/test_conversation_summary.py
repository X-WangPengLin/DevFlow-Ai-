import json

import pytest

from devflow_rag import conversation_summary as summary, knowledge, query_rewrite
from devflow_rag.context_budget import ContextLimit


def row(phase=1, body="Pod staging/web-a FailedScheduling", polarity="AFFIRMED"):
    return {"phase": phase, "body": body, "input_kind": "output", "status": "RECORDED",
            "fingerprint": str(phase), "decision": {"report": {"observations": [
                {"observation_id": f"{phase}:1", "subject": {"type": "pod", "name": "web-a", "namespace": "staging"},
                 "predicate": "FailedScheduling", "polarity": polarity}]}}}


def mock_model(monkeypatch, refs):
    monkeypatch.setattr(knowledge, "ollama_models", lambda: {"qwen3:8b": "test-model"})
    def mock(path, payload, **kw):
        assert path == "/api/chat" and payload["format"] == summary.Selection.model_json_schema()
        assert payload["options"]["num_predict"] == 256
        return {"done": True, "message": {"content": json.dumps({"refs": refs})},
                "prompt_eval_count": 88, "eval_count": 9}
    monkeypatch.setattr(knowledge, "_ollama", mock)


def test_budget_required_first_and_output_schema_reserved():
    budget = ContextLimit(440, 50).assemble("System", {"authority": ["current counterevidence"]},
                                             {"recent": ["x" * 1000, "short"], "summary": ["s" * 1000]},
                                             {"type":"object"})
    assert budget["feasible"] and budget["prompt_estimate"] + 50 <= 440
    assert budget["data"]["authority"] == ["current counterevidence"]
    assert budget["data"]["recent"] == ["short"] and "summary" not in budget["data"]
    assert budget["schema_and_template"] > 192


def test_summary_links_real_refs_and_pins_negated_observations(monkeypatch):
    first = row()
    second = row(2, "No longer FailedScheduling", "NEGATED")
    mock_model(monkeypatch, ["1:report", "2:report"])
    result, metrics = summary.summarize(None, [first, second], {"product_version": "1.36"})
    assert metrics["called"] and metrics["input_tokens"] == 88
    assert result["scope"]["product_version"] == "1.36"
    assert result["entries"][1]["kind"] == "counterevidence"
    assert result["entries"][1]["source_observation_id"] == "2:1"
    assert summary.fingerprint([first]) != summary.fingerprint([{**first, "body": "changed"}])
    assert first["decision"]["report"]["observations"][0]["polarity"] == "AFFIRMED"


@pytest.mark.parametrize("refs", [["fake"], ["1:report", "1:report"], ["2:report"]])
def test_duplicate_or_unanchored_references_never_publish(monkeypatch, refs):
    mock_model(monkeypatch, refs)
    result, metrics = summary.summarize(None, [row()], None)
    assert result is None and metrics["reason"] == "invalid_references"


def test_model_failure_has_no_fake_usage_or_summary(monkeypatch):
    monkeypatch.setattr(knowledge, "ollama_models", lambda: {"qwen3:8b": "test-model"})
    def timeout(*args, **kwargs):
        raise TimeoutError()
    monkeypatch.setattr(knowledge, "_ollama", timeout)
    result, info = summary.summarize(None, [row()], None)
    assert result is None and info["reason"] == "timeout" and info["input_tokens"] is None


def test_rewrite_uses_only_verified_current_subject(monkeypatch):
    def rewrite(question, subjects=(), *, conversation=None):
        return question, subjects, conversation
    monkeypatch.setattr(query_rewrite, "rewrite", rewrite)
    pod = {"type": "pod", "name": "web-a", "namespace": "staging"}
    ctx = {"status": "ready", "authority": {"observations": [{"subject": pod, "status": "ACTIVE"}]},
           "summary": {"entries": [{"subject": pod, "kind": "observed"}]},
           "recent": [{"phase": 4, "text": "Current check produced no output"}]}
    assert not summary.rewrite_question("它是什么？", ctx, "recent")[1]
    assert summary.rewrite_question("它是什么？", ctx, "summary")[1][0].label == "pod web-a namespace staging"
    ctx["authority"]["observations"][0]["status"] = "INACTIVE"
    assert not summary.rewrite_question("它是什么？", ctx, "summary")[1]
