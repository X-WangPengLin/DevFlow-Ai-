"""Bounded local model adapter. Timeout terminates and reaps the actual inference child."""

import atexit
import json
import math
import os
import select
import subprocess
import threading
from pathlib import Path
from time import monotonic, perf_counter

from devflow_rag.core.config import get_settings

ROOT = Path(__file__).resolve().parents[4]


class RerankError(Exception):
    pass


class CrossEncoder:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.process = None
        self.metadata = {}

    def close(self) -> None:
        if self.process is not None:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait()
            self.process.stdin.close()
            self.process.stdout.close()
            self.process = None

    def _read(self, deadline: float) -> dict:
        chunks = bytearray()
        fd = self.process.stdout.fileno()
        while len(chunks) < 65536:
            if not select.select([fd], [], [], max(0, deadline - monotonic()))[0]:
                raise RerankError("timeout")
            data = os.read(fd, 65536)
            if not data:
                raise RerankError("worker_exited")
            chunks.extend(data)
            if b"\n" in chunks:
                try:
                    message = json.loads(chunks)
                except (UnicodeError, ValueError) as exc:
                    raise RerankError("invalid_output") from exc
                if not isinstance(message, dict):
                    raise RerankError("invalid_output")
                return message
        raise RerankError("invalid_output")

    def _write(self, payload: bytes, deadline: float) -> None:
        fd = self.process.stdin.fileno()
        remaining = memoryview(payload)
        while remaining:
            if not select.select([], [fd], [], max(0, deadline - monotonic()))[1]:
                raise RerankError("timeout")
            try:
                remaining = remaining[os.write(fd, remaining[:4096]):]
            except BlockingIOError:
                continue

    def rerank(self, query: str, candidates: list[dict], top_n: int, *, token_trace: bool = False, deadline_at: float | None = None, windows: bool = False) -> tuple[list[dict], dict]:
        settings = get_settings()
        pool = candidates[:settings.rerank_max_candidates]
        info = {"model": settings.rerank_model, "revision": settings.rerank_revision, "candidate_count": len(pool),
                "input_count": len(candidates), "batch_size": settings.rerank_batch_size,
                "max_length": settings.rerank_max_length, "timeout_seconds": settings.rerank_timeout}
        if not pool:
            return [], {**info, "executed": False, "reason": "empty_candidates"}
        if not self.lock.acquire(blocking=False):
            raise RerankError("busy")
        try:
            if not settings.rerank_enabled:
                raise RerankError("disabled")
            started = perf_counter()
            deadline = monotonic() + settings.rerank_timeout
            if deadline_at is not None:
                deadline = min(deadline, deadline_at)
            if self.process is None or self.process.poll() is not None:
                self.close()
                python = Path(settings.rerank_python or ROOT / "data/models/rerank-venv/bin/python")
                model = Path(settings.rerank_dir or ROOT / "data/models/mmarco-minilm-arm64")
                if not python.is_file() or not all((model / name).is_file() for name in ("model_qint8_arm64.onnx", "tokenizer.json")):
                    raise RerankError("model_not_installed")
                self.process = subprocess.Popen(
                    [str(python), str(Path(__file__).with_name("rerank_worker.py")), str(model), str(settings.rerank_threads)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
                )
                os.set_blocking(self.process.stdin.fileno(), False)
                try:
                    self.metadata = self._read(deadline)
                except RerankError as exc:
                    raise RerankError("model_load_failed" if str(exc) == "worker_exited" else str(exc)) from exc
                if self.metadata.get("ready") is not True:
                    raise RerankError("model_load_failed")
            load_ms = round((perf_counter() - started) * 1000, 2)
            scoring = perf_counter()
            payload = {"query": query, "texts": [item["excerpt"] for item in pool],
                       "max_length": settings.rerank_max_length, "batch_size": settings.rerank_batch_size,
                       "token_trace": token_trace, "windows": windows}
            self._write(json.dumps(payload, ensure_ascii=False).encode() + b"\n", deadline)
            answer = self._read(deadline)
            if "error" in answer:
                raise RerankError("inference_failed")
            scores = answer.get("scores")
            if not isinstance(scores, list) or len(scores) != len(pool) or any(
                type(score) not in (int, float) or not math.isfinite(score) for score in scores
            ):
                raise RerankError("invalid_output")
            scored = [{**item, "pre_rerank_rank": rank, "rerank_score": score, "score": score}
                      for rank, (item, score) in enumerate(zip(pool, scores), 1)]
            ordered = sorted(scored, key=lambda item: (-item["score"], item["pre_rerank_rank"]))[:top_n]
            return ordered, {**info, **self.metadata, "executed": True, "load_ms": load_ms,
                             "inference_ms": round((perf_counter() - scoring) * 1000, 2),
                             "windowed_passages": answer.get("windowed_passages", []), "truncated": answer["truncated"], "truncated_indices": answer.get("truncated_indices"),
                             **({"token_trace": answer["token_trace"]} if token_trace else {}),
                             "peak_rss": answer["peak_rss"], "rss_unit": answer["rss_unit"]}
        except (OSError, ValueError, KeyError, RerankError) as exc:
            self.close()
            if isinstance(exc, RerankError):
                raise
            raise RerankError("worker_io_error") from exc
        finally:
            self.lock.release()


encoder = CrossEncoder()
atexit.register(encoder.close)
