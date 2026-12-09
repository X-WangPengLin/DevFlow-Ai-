"""Offline checks do not count as human approval or run retrieval."""

import fcntl
import io
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from devflow_rag.main import app

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devflow_rag import m1_candidate_audit as audit  # noqa: E402
import evaluate_m1  # noqa: E402


def test_current_candidates_have_verifiable_originals() -> None:
    checks = audit.audit()
    assert len(checks) == 50
    assert not [item for item in checks if item["errors"]]
    assert {item["row"]["id"]: item["historical_rank"] for item in checks if item["historical_rank"]} == audit.HISTORICAL_MISSES
    row = checks[0]["row"]
    assert audit.version({**row, "review_status": "approved"}) == audit.version(row)
    assert audit.version({**row, "question": row["question"] + "?"}) != audit.version(row)


def test_simple_page_data_has_answers_and_no_automatic_approval(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(audit, "EVENTS", tmp_path / "events.jsonl")
    monkeypatch.setattr(audit, "SIMPLE_REPORT", tmp_path / "summary.md")
    client = TestClient(app)
    response = client.get("/api/evaluation/simple")
    assert response.status_code == 200
    data = response.json()
    assert len(data["items"]) == 50 and data["approved"] == 0
    assert data["items"][0]["historical_rank"] == 14
    assert all(item["answer"] and item["decision"] is None for item in data["items"])
    assert client.post("/api/evaluation/simple/baseline/run").status_code == 409
    first = data["items"][0]
    rejected = client.post(f"/api/evaluation/simple/{first['id']}/decisions", json={
        "decision": "approve", "actor": "", "version": first["version"]})
    assert rejected.status_code == 422
    assert not audit.EVENTS.exists()
    saved = client.post(f"/api/evaluation/simple/{first['id']}/decisions", json={
        "decision": "needs_revision", "actor": "Tester", "version": first["version"]})
    assert saved.status_code == 201
    assert saved.json()["state"]["completed"] == 1
    assert saved.json()["state"]["approved"] == 0
    assert audit.EVENTS.exists() and audit.SIMPLE_REPORT.exists()
    assert client.get("/api/evaluation/simple").json()["items"][0]["decision"] == "needs_revision"


def test_human_log_is_append_only_and_gate_rejects_incomplete_review(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(audit, "EVENTS", tmp_path / "reviews.jsonl")
    with pytest.raises(ValueError, match="没有人工审核记录"):
        audit.admitted()
    monkeypatch.setattr(evaluate_m1, "post", lambda *_: pytest.fail("Gate must reject before HTTP retrieval"))
    with pytest.raises(SystemExit, match="没有人工审核记录"):
        evaluate_m1.main(1, reviewed=True)
    item = audit.audit()[0]
    question_id, version = item["row"]["id"], item["version"]
    with pytest.raises(ValueError, match="版本已变化"):
        audit.review(question_id, "approve", "Tester", "Original document", "Checked", "bad")
    first = audit.review(question_id, "needs_revision", "Tester", "Original document", "Needs checking", version)
    second = audit.review(question_id, "approve", "Tester", "Original document", "Checked source and answer", version)
    assert first["sequence"] == 1 and second["sequence"] == 2
    assert len(audit._read_events(audit.EVENTS.open(encoding="utf-8"))) == 2
    with pytest.raises(ValueError, match="当前 1 道"):
        audit.admitted()
    data = audit.EVENTS.read_text()
    audit.EVENTS.write_text(data.replace("Needs checking", "Changed silently"))
    with pytest.raises(ValueError, match="校验失败"):
        audit.admitted()


def test_changed_answer_invalidates_displayed_version_and_prior_decision(tmp_path: Path, monkeypatch) -> None:
    answers = json.loads(audit.ANSWERS.read_text())
    guide = tmp_path / "answers.json"
    guide.write_text(json.dumps(answers))
    monkeypatch.setattr(audit, "ANSWERS", guide)
    monkeypatch.setattr(audit, "EVENTS", tmp_path / "events.jsonl")
    item = audit.review_items()["items"][0]
    audit.review(item["id"], "approve", "Test Reviewer", "Test source", "Test reason", item["version"])
    answers[item["id"]] += " 修改后的参考答案"
    guide.write_text(json.dumps(answers))
    assert audit.review_items()["approved"] == 0
    with pytest.raises(ValueError, match="版本已变化"):
        audit.review(item["id"], "approve", "Test Reviewer", "Test source", "Test reason", item["version"])


def test_baseline_corpus_check_rejects_extra_or_unusable_documents(monkeypatch) -> None:
    source = {"filename": "source.md", "sha256": "expected"}
    ready = {**source, "status": "ready", "embedding_model": "model", "chunk_count": 1}
    documents = [ready]
    monkeypatch.setattr(evaluate_m1, "urlopen",
                        lambda *_args, **_kwargs: io.BytesIO(json.dumps(documents).encode()))
    assert evaluate_m1.check_corpus(1, "model", [source]) == [ready]
    documents.append({**ready, "filename": "unrelated.md"})
    with pytest.raises(ValueError, match="固定语料不一致"):
        evaluate_m1.check_corpus(1, "model", [source])
    documents[:] = [{**ready, "chunk_count": 0}]
    with pytest.raises(ValueError, match="固定语料不一致"):
        evaluate_m1.check_corpus(1, "model", [source])


def test_reviewed_run_returns_downloadable_artifacts(tmp_path: Path, monkeypatch, capsys) -> None:
    manifest = tmp_path / "datasets" / "m1-corpus-manifest.json"
    manifest.parent.mkdir()
    manifest.write_text("[]")
    exported = tmp_path / "reviewed.jsonl"
    exported.write_text("test snapshot")
    positive = {"id": "A", "question": "positive", "answerable": "true", "filename": "source.md"}
    negative = {"id": "B", "question": "negative", "answerable": "false"}
    monkeypatch.setattr(evaluate_m1, "ROOT", tmp_path)
    monkeypatch.setattr(evaluate_m1, "admitted", lambda: [positive, negative])
    monkeypatch.setattr(evaluate_m1, "export_reviewed", lambda: exported)
    monkeypatch.setattr(evaluate_m1, "check_corpus", lambda *_: [])
    monkeypatch.setattr(evaluate_m1, "post", lambda path, _: [] if path.endswith("/search") else
                        {"answerable": False, "citations": []})
    monkeypatch.setattr(evaluate_m1.subprocess, "run", lambda *_args, **_kwargs:
                        type("Revision", (), {"stdout": "test-revision"})())
    evaluate_m1.main(1, reviewed=True)
    result = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert Path(result["report"]).is_file() and Path(result["results"]).is_file()
    assert result["evidence_recall_at_5"] == 0 and result["correct_refusal_rate"] == 1


def test_interrupted_baseline_can_restart_without_duplicate_worker(tmp_path, monkeypatch) -> None:
    status_path = tmp_path / "status.json"
    monkeypatch.setattr(audit, "BASELINE_STATUS", status_path)
    monkeypatch.setattr(audit, "admitted", lambda: [])
    version = audit.dataset_version(audit.load()[0])
    status_path.write_text(json.dumps({"state": "running", "dataset_version": version}))
    report = tmp_path / "report.md"
    results = tmp_path / "results.jsonl"

    def evaluate(*args, **kwargs):
        assert audit.baseline_status()["state"] == "running"
        report.write_text("test report")
        results.write_text("test results")
        return type("Result", (), {"returncode": 0, "stdout": json.dumps({
            "report": str(report), "results": str(results)
        })})()

    monkeypatch.setattr(audit.subprocess, "run", evaluate)
    with status_path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        audit.run_baseline()
        assert not report.exists()
    assert audit.baseline_status()["state"] == "failed"
    audit.run_baseline()
    assert audit.baseline_status()["state"] == "complete"
    results.unlink()
    assert audit.baseline_status()["state"] == "failed"


def test_review_is_saved_even_if_summary_cannot_be_written(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(audit, "EVENTS", tmp_path / "events.jsonl")
    monkeypatch.setattr(audit, "SIMPLE_REPORT", tmp_path)  # A directory cannot be replaced by a summary file.
    client = TestClient(app)
    path = "/api/evaluation/simple"
    item = client.get(path).json()["items"][0]
    response = client.post(f"{path}/{item['id']}/decisions", json={
        "decision": "needs_revision", "actor": "Test Reviewer", "version": item["version"],
    })
    assert response.status_code == 201 and response.json()["warning"]
    assert client.get(path).json()["items"][0]["decision"] == "needs_revision"
