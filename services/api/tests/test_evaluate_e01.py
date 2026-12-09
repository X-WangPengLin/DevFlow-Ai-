"""Evaluation-specific correctness and preflight tests."""

import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import evaluate_e01 as e


def test_evidence_span_matches_union_in_served_order():
    source = {"filename": "a.md", "sha256": "x", "page": 2}
    targets = [{**source, "start": 2, "end": 10}, {**source, "start": 5, "end": 9}]
    hits = [{**source, "page": 1, "source_start": 2, "source_end": 10, "score": .5},
            {**source, "source_start": 5, "source_end": 10, "score": .5},
            {**source, "source_start": 2, "source_end": 5, "score": .5}]
    assert e.coverage_ranks(targets, hits) == [3, 2]
    assert e.coverage_ranks(targets, hits[:2]) == [None, 2]
    assert e.coverage_ranks([], hits) == []


def test_metrics_do_not_count_negative_or_fallback_as_model_success():
    mode = "dense_cross_encoder"
    base = {"ranks": [2, None], "pool_ranks": [2, 3], "effective_mode": mode, "total_ms": 10,
            "rerank_executed": True, "degraded": False, "model": {"inference_ms": 3}}
    rows = [{"stages": {mode: row}} for row in [
        base, {**base, "ranks": [], "pool_ranks": []},
        {**base, "effective_mode": "dense", "rerank_executed": False, "degraded": True},
    ]] + [{"error_type": "TimeoutError"}]
    result = e.retrieval_summary(rows, [mode], 5)[mode]
    assert result["executed"] == 2 and result["positive_scored"] == 1
    assert result["hit_at_k"] == 1 and result["annotated_span_recall_at_k"] == result["mrr_at_k"] == .5
    assert result["ndcg_at_k"] is None and result["degraded"] == result["failed"] == 1
    assert result["inference_ms_p50_p95"] == [3, 3]


def test_memory_leak_checks_subject_and_observation():
    probe = {"initial": "Pod local/current CrashLoopBackOff", "inputs": []}
    e.verify_memory_isolation([probe], {"archive-a": "Pod archival/old CrashLoopBackOff"})
    with pytest.raises(ValueError, match="overlaps"):
        e.verify_memory_isolation([probe], {"archive-a": "pod LOCAL/CURRENT FailedScheduling"})
    with pytest.raises(ValueError, match="repeats"):
        e.verify_memory_isolation([{**probe, "inputs": [["termination", e.ARCHIVE_OBSERVATION]]}], {})


def test_formal_wrapper_exports_blocked_before_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(e, "provenance", lambda: {})
    monkeypatch.setattr(e, "audit_reviews", lambda: {"formal_gate": {"status": "BLOCKED"}})

    def missing():
        raise ValueError("Signed freeze manifest is missing")

    def no_runtime(*args):
        pytest.fail("Formal evaluation touched runtime before gate")

    monkeypatch.setattr(e.pilot_evaluation, "freeze_gate", missing)
    monkeypatch.setattr(e, "require_evaluation_database", no_runtime)
    monkeypatch.setattr(e, "model_versions", no_runtime)
    args = Namespace(experiment="formal-pilot", output=tmp_path, base_id=2)
    assert e.run(args) == 2
    run, = tmp_path.iterdir()
    assert json.loads((run / "summary.json").read_text())["status"] == "BLOCKED"
    assert (run / "results.jsonl").read_text() == ""


def test_stable_fingerprints_change_with_content():
    assert e.fingerprint({"a": 1, "b": 2}) == e.fingerprint({"b": 2, "a": 1})
    assert e.fingerprint({"a": 1}) != e.fingerprint({"a": 2})


def test_formal_corpus_rejects_development_bytes(monkeypatch, tmp_path):
    manifest = tmp_path / "development.json"
    manifest.write_text('[{"sha256":"same-bytes"}]')
    monkeypatch.setattr(e.audit, "MANIFEST", manifest)
    monkeypatch.setattr(e.pilot_evaluation, "isolated_base", lambda *args, **kwargs: None)
    with pytest.raises(ValueError, match="development corpus"):
        e.check_formal_isolation(2, {"base_id": 2}, {"other-name": {"sha256": "same-bytes"}})
