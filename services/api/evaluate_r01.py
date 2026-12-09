"""Run seven-way R-01 development diagnostics. This does not run a formal baseline."""

import argparse
import hashlib
import json
import math
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

from evaluate_m1 import ROOT, check_corpus, post
from evaluate_m2 import evidence_rank
from devflow_rag.core.config import get_settings
from devflow_rag.m1_candidate_audit import HISTORICAL_MISSES, MANIFEST, audit, dataset_version, load

MODES = ("dense", "bm25", "rrf", "rerank", "guarded_rrf", "dense_cross_encoder", "hybrid_cross_encoder")


def percentile(values: list[float]) -> float:
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-id", type=int, default=1)
    parser.add_argument("--id", action="append")
    args = parser.parse_args()
    rows = [item["row"] for item in audit() if not item["errors"] and item["row"]["answerable"] == "true"]
    if args.id:
        rows = [row for row in rows if row["id"] in args.id]
        if len(rows) != len(set(args.id)):
            parser.error("Some requested development question IDs do not exist or are invalid")
    elif len(rows) != 48:
        parser.error("Expected 48 valid development positives")
    model = get_settings().embedding_model
    manifest = MANIFEST.read_bytes()
    fingerprint = dataset_version(load()[0])
    corpus = check_corpus(args.base_id, model, json.loads(manifest), indexed_only=True)
    output = ROOT / "data/evaluation-runs" / datetime.now(timezone.utc).strftime("r01-development-%Y%m%dT%H%M%S%fZ")
    output.mkdir(parents=True)
    print(output, flush=True)
    paths = ["services/api/evaluate_r01.py", "services/api/src/devflow_rag/cross_encoder.py",
             "services/api/src/devflow_rag/retrieval_lab.py", "services/api/src/devflow_rag/rerank_worker.py",
             "services/api/src/devflow_rag/knowledge.py", "services/api/src/devflow_rag/core/config.py"]
    provenance = {"git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                  "code_sha256": {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in paths},
                  "dataset_sha256": fingerprint, "manifest_sha256": hashlib.sha256(manifest).hexdigest(),
                  "indexed_documents": [{k: item[k] for k in ("id", "filename", "sha256", "product", "product_version", "chunk_count")}
                                        for item in corpus],
                  "purpose": "development_only", "embedding_model": model}
    (output / "provenance.json").write_text(json.dumps(provenance, indent=2, ensure_ascii=False))
    traces = []
    with (output / "traces.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            trace = post(f"/api/knowledge-bases/{args.base_id}/retrieval-comparison",
                         {"question": row["question"], "top_k": 10, "cross_encoder": True, "include_candidates": True})
            trace["question_id"] = row["id"]
            trace["target_source"] = {key: row[key] for key in
                                      ("filename", "source_sha256", "page", "source_start", "source_end")}
            trace["target_in_scope"] = row["filename"] in trace["corpus_documents"]
            trace["evidence_ranks"] = {key: evidence_rank(trace["stages"][key]["candidates"], row) for key in MODES}
            trace["pool_ranks"] = {key: evidence_rank(trace["stages"][key]["pool"], row) for key in MODES}
            handle.write(json.dumps(trace, ensure_ascii=False) + "\n")
            handle.flush()
            traces.append(trace)
            print(row["id"], trace["evidence_ranks"], flush=True)
    stable = (corpus == check_corpus(args.base_id, model, json.loads(manifest), indexed_only=True)
              and MANIFEST.read_bytes() == manifest and dataset_version(load()[0]) == fingerprint)
    lines = ["# R-01 七路开发集对照", "", f"样本 {len(traces)}，语料与题集前后检查：{'一致' if stable else '发生变化'}。",
             "基于已标注证据的文档、哈希、页和跨度相交计算。模型未执行的题目单列，不计入模型分数。",
             "", "| 模式 | Top-5 | Top-10 | 池覆盖 | P50/P95 ms（策略路径） | 推理 P50/P95 ms | 降级 |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    incomplete = False
    for mode in MODES:
        model_mode = mode.endswith("cross_encoder")
        judged = [t for t in traces if not model_mode or t["stages"][mode]["rerank_executed"]]
        count = len(judged)
        top = [sum(0 < (t["evidence_ranks"][mode] or 0) <= k for t in judged) for k in (5, 10)]
        pool = sum(t["pool_ranks"][mode] is not None for t in traces)
        durations = [t["stages"][mode]["total_ms"] for t in traces]
        inference = [t["stages"][mode]["model"]["inference_ms"] for t in judged] if model_mode else []
        timing = f"{median(inference):.1f}/{percentile(inference):.1f}" if inference else "—"
        degraded = sum(t["stages"][mode]["degraded"] for t in traces)
        incomplete |= count != len(traces)
        lines.append(f"| {mode} | {top[0]}/{count} | {top[1]}/{count} | {pool}/{len(traces)} | "
                     f"{median(durations):.1f}/{percentile(durations):.1f} | {timing} | {degraded} |")
    lines.extend(["", "## 历史六道漏召回题", "",
                  "| 题号 | 目标文档在范围 | Dense 池 | BM25 池 | RRF | Dense CE 池→排名 | Hybrid CE 池→排名 |",
                  "|---|---|---:|---:|---:|---:|---:|"])
    for trace in traces:
        if trace["question_id"] not in HISTORICAL_MISSES:
            continue
        r, p = trace["evidence_ranks"], trace["pool_ranks"]
        lines.append(f"| {trace['question_id']} | {trace['target_in_scope']} | {r['dense'] or '—'} | "
                     f"{r['bm25'] or '—'} | {r['rrf'] or '—'} | {p['dense_cross_encoder'] or '—'}→{r['dense_cross_encoder'] or '—'} | "
                     f"{p['hybrid_cross_encoder'] or '—'}→{r['hybrid_cross_encoder'] or '—'} |")
    (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if incomplete or not stable:
        raise SystemExit("Unstable input or incomplete model execution; see report and traces")


if __name__ == "__main__":
    main()
