import os
import subprocess
import sys

import pytest

from devflow_rag import cross_encoder
from devflow_rag.core.config import Settings


def test_missing_model_and_empty_candidates(monkeypatch, tmp_path):
    monkeypatch.setattr(cross_encoder, "get_settings", lambda: Settings(rerank_dir=str(tmp_path)))
    worker = cross_encoder.CrossEncoder()
    assert worker.rerank("test", [], 5)[1]["reason"] == "empty_candidates"
    with pytest.raises(cross_encoder.RerankError, match="model_not_installed"):
        worker.rerank("test", [{"excerpt": "candidate"}], 5)
    assert worker.process is None


def test_concurrent_request_fails_fast():
    worker = cross_encoder.CrossEncoder()
    with worker.lock, pytest.raises(cross_encoder.RerankError, match="busy"):
        worker.rerank("test", [{"excerpt": "candidate"}], 5)


def inject_worker(worker, script):
    process = subprocess.Popen([sys.executable, "-u", "-c", script],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
    os.set_blocking(process.stdin.fileno(), False)
    worker.process = process
    return process


def test_timeout_kills_and_reaps_actual_child(monkeypatch):
    monkeypatch.setattr(cross_encoder, "get_settings", lambda: Settings(rerank_timeout=.15))
    worker = cross_encoder.CrossEncoder()
    process = inject_worker(worker, "import time; time.sleep(60)")
    with pytest.raises(cross_encoder.RerankError, match="timeout"):
        worker.rerank("test", [{"excerpt": "candidate"}], 5)
    assert worker.process is None and process.returncode is not None


@pytest.mark.parametrize("payload", ['{"scores":[NaN]}', '{"scores":[]}', '{"error":"RuntimeError"}', '[]', 'not JSON'])
def test_invalid_child_reply_reaps_child(payload):
    worker = cross_encoder.CrossEncoder()
    process = inject_worker(worker, f"input(); print({payload!r}); import time; time.sleep(60)")
    with pytest.raises(cross_encoder.RerankError, match="invalid_output|inference_failed"):
        worker.rerank("test", [{"excerpt": "candidate"}], 5)
    assert worker.process is None and process.returncode is not None


def test_budget_sort_provenance_and_truncation(monkeypatch):
    monkeypatch.setattr(cross_encoder, "get_settings", lambda: Settings(rerank_max_candidates=2))
    worker = cross_encoder.CrossEncoder()
    script = """import json
x=json.loads(input())
assert len(x['texts']) == 2 and x['max_length'] == 256 and x['batch_size'] == 8
print(json.dumps({'scores':[-1, 3], 'truncated':1,'peak_rss':42,'rss_unit':'bytes'}))
"""
    inject_worker(worker, script)
    try:
        inputs = [{"chunk_id": i, "excerpt": str(i), "source_start": i} for i in [1,2,3]]
        results, metrics = worker.rerank("test", inputs, 2)
        assert [item["chunk_id"] for item in results] == [2,1]
        assert results[0]["source_start"] == results[0]["pre_rerank_rank"] == 2
        assert metrics["candidate_count"] == 2 and metrics["input_count"] == 3 and metrics["truncated"] == 1
        assert "score" not in inputs[0]
    finally:
        worker.close()
