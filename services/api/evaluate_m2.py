"""Compare retrieval stages on the development diagnostics, without generating answers."""

import argparse
import json
import math
from datetime import datetime, timezone
from statistics import median

from evaluate_m1 import ROOT, check_corpus, post
from devflow_rag.core.config import get_settings
from devflow_rag.m1_candidate_audit import MANIFEST, audit, dataset_version, load

STAGES = ("dense", "bm25", "rrf", "rerank", "guarded_rrf")


def evidence_rank(hits: list[dict], row: dict) -> int | None:
    for hit in hits:
        if (hit["filename"] == row["filename"] and hit["sha256"] == row["source_sha256"]
                and hit["page"] == (int(row["page"]) if row["page"] else None)
                and hit["source_start"] is not None and hit["source_end"] is not None
                and hit["source_start"] < int(row["source_end"])
                and hit["source_end"] > int(row["source_start"])):
            return hit["rank"]
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-id", type=int, default=1)
    parser.add_argument("--top-k", type=int, default=5, choices=range(1, 11))
    parser.add_argument("--id", action="append", help="Limit the run to selected positive development questions")
    args = parser.parse_args()

    checks = audit()
    positives = {item["row"]["id"]: item for item in checks if item["row"]["answerable"] == "true"}
    chosen = list(dict.fromkeys(args.id)) if args.id else list(positives)
    if not chosen or any(item not in positives or positives[item]["errors"] for item in chosen):
        parser.error("题号须对应原件核验通过的开发集正例")
    manifest_data = MANIFEST.read_bytes()
    manifest = json.loads(manifest_data)
    version = dataset_version(load()[0])
    model = get_settings().embedding_model
    documents = check_corpus(args.base_id, model, manifest, indexed_only=True)
    traces = []
    for question_id in chosen:
        row = positives[question_id]["row"]
        trace = post(f"/api/knowledge-bases/{args.base_id}/retrieval-comparison",
                     {"question": row["question"], "top_k": args.top_k})
        if trace["config"]["embedding_model"] != model:
            raise ValueError("评测期间 Embedding 模型配置不一致")
        trace["question_id"] = question_id
        trace["evidence_ranks"] = {key: evidence_rank(trace["stages"][key]["hits"], row) for key in STAGES}
        traces.append(trace)
    if (check_corpus(args.base_id, model, manifest, indexed_only=True) != documents or MANIFEST.read_bytes() != manifest_data
            or dataset_version(load()[0]) != version):
        raise ValueError("评测期间知识库或题集发生变化")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = ROOT / "data/evaluation-runs" / f"m2-development-{stamp}"
    output.mkdir(parents=True)
    lines = ["# M2 开发诊断检索对照", "",
             f"知识库 {args.base_id}，题数 {len(traces)}，Top-{args.top_k}。只测开发集正例的已标注证据，命中定义为同文件哈希、同页且原文区间相交。",
             "数据用于开发诊断。独立验收需使用另外的审核与冻结流程。", "",
             f"题集指纹 `{version}`，Embedding `{model}`。参数和语料范围指纹见逐题记录。", "",
             f"| 策略 | 命中题数 | Recall@{args.top_k} | MRR@{args.top_k} | 阶段 P50 ms | 阶段 P95 ms |",
             "|---|---:|---:|---:|---:|---:|"]
    for key in STAGES:
        ranks = [item["evidence_ranks"][key] for item in traces]
        found = sum(rank is not None for rank in ranks)
        mrr = sum(1 / rank for rank in ranks if rank is not None) / len(traces)
        timings = sorted(item["stages"][key]["elapsed_ms"] for item in traces)
        p95 = timings[math.ceil(0.95 * len(timings)) - 1]
        lines.append(f"| {key} | {found}/{len(traces)} | {found / len(traces):.3f} | {mrr:.3f} | {median(timings):.2f} | {p95:.2f} |")
    lines.extend(["", "阶段耗时单独计量。融合和重排的数字不包含召回阶段耗时。", "",
                  "## 与 Dense 的逐题差异", "",
                  "| 策略 | 找回的题 | 丢失的题 |", "|---|---|---|"])
    for key in STAGES[1:]:
        gained = [trace["question_id"] for trace in traces
                  if trace["evidence_ranks"]["dense"] is None and trace["evidence_ranks"][key] is not None]
        lost = [trace["question_id"] for trace in traces
                if trace["evidence_ranks"]["dense"] is not None and trace["evidence_ranks"][key] is None]
        lines.append(f"| {key} | {', '.join(gained) or '—'} | {', '.join(lost) or '—'} |")
    (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (output / "traces.jsonl").write_text("".join(json.dumps(trace, ensure_ascii=False) + "\n" for trace in traces), encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
