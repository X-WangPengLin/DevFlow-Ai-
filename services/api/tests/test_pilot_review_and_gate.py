import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pilot_evaluation
from devflow_rag import pilot_review
from devflow_rag.main import app


def test_pilot_reviews_append_and_detect_tampering(tmp_path: Path, monkeypatch) -> None:
    # Test identities and decisions exist only in a temporary file, never in the live ledger.
    monkeypatch.setattr(pilot_review, "EVENTS", tmp_path / "reviews.jsonl")
    monkeypatch.setattr(pilot_review, "_verify_sources", lambda _question: None)
    client = TestClient(app)
    listing = client.get("/api/pilot/questions")
    assert listing.status_code == 200
    question = listing.json()["questions"][0]
    assert question["review_progress"]["owner"] is False
    endpoint = f"/api/pilot/questions/{question['id']}/reviews"
    payload = {"question_version": question["question_version"], "role": "owner",
               "decision": "approved", "actor": "Review Person A", "reason": "Source checked", "verified": True}
    assert client.post(endpoint, json={**payload, "verified": False}).status_code == 422
    first = client.post(endpoint, json=payload)
    assert first.status_code == 201 and first.json()["sequence"] == 1
    assert client.get(f"/api/pilot/questions/{question['id']}/history").status_code == 403
    assert client.post(endpoint, json={**payload, "role": "second"}).status_code == 422
    second = client.post(endpoint, json={**payload, "role": "second", "actor": "Review Person B"})
    assert second.status_code == 201 and second.json()["sequence"] == 2
    assert client.post(endpoint, json={**payload, "role": "second", "actor": "Review Person B"}).status_code == 409
    assert len(client.get(f"/api/pilot/questions/{question['id']}/history").json()) == 2
    assert client.post(endpoint, json={**payload, "role": "adjudicator", "actor": "Review Person C"}).status_code == 422
    events = pilot_review.EVENTS
    lines = events.read_text().splitlines()
    changed = json.loads(lines[0]); changed["decision"] = "rejected"
    lines[0] = json.dumps(changed)
    events.write_text("\n".join(lines) + "\n")
    assert client.get("/api/pilot/questions").status_code == 409


def test_formal_pilot_gate_blocks_before_search_or_answer(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pilot_review, "EVENTS", tmp_path / "empty-reviews.jsonl")
    def forbidden(*_args, **_kwargs):
        raise AssertionError("Search, answer, and DB must not be called before the gate")
    monkeypatch.setattr(pilot_evaluation.knowledge, "search", forbidden)
    monkeypatch.setattr(pilot_evaluation.knowledge, "answer", forbidden)
    monkeypatch.setattr(pilot_evaluation.knowledge, "ingest", forbidden)
    monkeypatch.setattr(pilot_evaluation, "isolated_base", forbidden)
    with pytest.raises(ValueError, match="Two distinct human reviews"):
        pilot_evaluation.evaluate(base_id=2)
    with pytest.raises(ValueError, match="Two distinct human reviews"):
        pilot_evaluation.import_approved_sources(base_id=2)


def test_multi_evidence_requires_full_span_coverage() -> None:
    question = {"evidence": [
        {"source_id": "A", "sha256": "a", "start": 10, "end": 20},
        {"source_id": "B", "sha256": "b", "start": 4, "end": 8},
    ]}
    expected = {"A": {"filename": "a.md"}, "B": {"filename": "b.md"}}
    hits = [{"filename": "a.md", "sha256": "a", "source_start": 10, "source_end": 15},
            {"filename": "b.md", "sha256": "b", "source_start": 4, "source_end": 8},
            {"filename": "a.md", "sha256": "a", "source_start": 15, "source_end": 20}]
    assert pilot_evaluation.evidence_ranks(question, hits, expected) == [3, 2]
    assert pilot_evaluation.evidence_ranks(question, hits[:2], expected) == [None, 2]


def test_freeze_gate_still_blocks_after_review_gate(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pilot_evaluation, "review_gate", lambda: ([], "test-dataset", "test-head"))
    with pytest.raises(ValueError, match="Signed freeze manifest is missing"):
        pilot_evaluation.freeze_gate(tmp_path / "not-signed.json")


def test_empty_pilot_base_is_separate_and_has_no_documents() -> None:
    # This creates or checks only the empty namespace; no source is uploaded.
    from sqlalchemy import select
    prepared = pilot_evaluation.prepare_empty_base()
    assert prepared["document_count"] == 0
    with pilot_evaluation.knowledge.SessionLocal() as session:
        base = session.scalar(select(pilot_evaluation.knowledge.KnowledgeBase).where(
            pilot_evaluation.knowledge.KnowledgeBase.name == pilot_evaluation.BASE_NAME))
        assert base is not None
        assert base.id == prepared["base_id"]
        docs = session.scalars(select(pilot_evaluation.knowledge.Document).where(
            pilot_evaluation.knowledge.Document.knowledge_base_id == base.id)).all()
        assert docs == []
