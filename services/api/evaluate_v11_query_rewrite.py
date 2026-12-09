"""Measure Query Rewrite on the fixed M1 development corpus and controlled variants."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import median
from urllib.request import urlopen

from sqlalchemy import func, select

from evaluate_e01 import provenance
from evaluate_m2 import evidence_rank
from evaluate_r01 import percentile
from devflow_rag import knowledge, query_retrieval, query_rewrite
from devflow_rag.core.config import get_settings
from devflow_rag.m1_candidate_audit import MANIFEST, ROOT, audit, dataset_version, digest, load

SAMPLES = ROOT / "datasets/v11-query-rewrite-development.jsonl"
STRATEGIES = ("original", "rewrite", "union")


def model_digests() -> dict:
    settings = get_settings()
    with urlopen(settings.ollama_url.rstrip("/") + "/api/tags", timeout=5) as response:
        models = {item["name"]: item["digest"] for item in json.load(response)["models"]}
    return {name: models[name] for name in {settings.embedding_model,
                                           settings.query_rewrite_model or settings.chat_model}}


def corpus_inventory(base_id: int) -> list:
    doc, chunk = knowledge.Document, knowledge.Chunk
    with knowledge.SessionLocal() as session:
        return [list(row) for row in session.execute(
            select(doc.filename, doc.sha256, doc.product, doc.product_version, func.count(chunk.id))
            .join(chunk, chunk.document_id == doc.id).where(*knowledge.search_scope(session, base_id, ""))
            .group_by(doc.id).order_by(doc.filename))]


def slim(value):
    if isinstance(value, dict):
        return {k: slim(v) for k, v in value.items() if k != "excerpt"}
    if isinstance(value, list):
        return [slim(item) for item in value]
    return value


def measure(trace: dict, target: dict | None) -> dict:
    evidence = (lambda items: evidence_rank(items, target)) if target else (lambda _: None)
    result = {}
    for name, path in trace["paths"].items():
        model = path["hybrid_cross_encoder"]
        pool_rank = evidence(model["pool"])
        truncated = model["model"].get("truncated_indices")
        pool_matches = [item for item in model["pool"] if evidence([item])]
        branches = [trace["branches"][branch] for branch in path["query_branches"]]
        rewrite_ms = trace["rewrite"]["elapsed_ms"] if name != "original" else 0
        dense_ms = sum(branch["dense_ms"] for branch in branches)
        hybrid_ms = dense_ms + sum(branch["bm25_ms"] for branch in branches) + path["fusion_ms"]
        common_ms = trace["corpus_load_ms"] + path["merge_ms"] + rewrite_ms
        result[name] = {
            "dense_rank": evidence(path["dense"]["pool"]), "bm25_rank": evidence(path["bm25_candidates"]),
            "rrf_rank": pool_rank, "hybrid_rank": evidence(model["ranked"]),
            "hybrid_pool_rank": pool_rank, "hybrid_rerank_executed": model["model"]["executed"],
            "target_pool_chunks": len(pool_matches),
            "target_pool_truncated": None if truncated is None else any(item["rank"] in truncated for item in pool_matches),
            "dense_path_ms": round(common_ms + dense_ms, 2),
            "hybrid_path_ms": round(common_ms + hybrid_ms + model["elapsed_ms"], 2),
            "effective_strategy": path["effective_strategy"], "query_attempts": len(branches),
        }
    return result


def summarize(rows: list[dict]) -> dict:
    positives = [row for row in rows if row["target"]]
    result = {}
    for strategy in STRATEGIES:
        for mode in ("dense", "hybrid"):
            measurements = [row["metrics"][strategy] for row in positives]
            rank = f"{mode}_rank"
            times = [row[f"{mode}_path_ms"] for row in measurements]
            ranks = [row[rank] for row in measurements]
            result[f"{strategy}_{mode}"] = {
                "judged": len(ranks),
                **{f"hit_at_{k}": sum(0 < (r or 0) <= k for r in ranks) for k in (1, 3, 5, 10)},
                "span_mrr_at_10": sum(1 / r for r in ranks if r and r <= 10) / len(ranks),
                "pool_covered": sum(bool(row["hybrid_pool_rank" if mode == "hybrid" else rank])
                                    for row in measurements),
                "p50_p95_ms": [median(times), percentile(times)],
                "query_attempts": sum(row["query_attempts"] for row in measurements),
                "strategy_fallbacks": sum(row["effective_strategy"] != strategy for row in measurements),
                "rerank_unexecuted": (sum(not row["hybrid_rerank_executed"] for row in measurements)
                                      if mode == "hybrid" else None),
                **{f"{direction}_hit_at_5": [row["id"] for row in positives if
                       ((row["metrics"][strategy][rank] or 99) <= 5) == (direction == "gained") and
                       ((row["metrics"]["original"][rank] or 99) <= 5) != (direction == "gained")]
                   for direction in ("gained", "lost")},
            }
    calls = [row["trace"]["rewrite"] for row in rows if row["trace"]["rewrite"]["calls"]]
    times = [r["elapsed_ms"] for r in calls]
    result["rewrite"] = {
        "records": len(rows), "calls": len(calls), "applied": sum(r["rewrite_applied"] for r in calls),
        "exact_original_preserved": sum(not r["rewrite_applied"] or
                                        r["rewritten_query"].startswith(r["original_query"] + "\n")
                                        for r in (row["trace"]["rewrite"] for row in rows)),
        "outcomes": Counter(row["trace"]["rewrite"]["fallback_reason"] or "applied" for row in rows),
        "p50_p95_ms": [median(times), percentile(times)] if times else None,
        "first_call_ms": times[0] if times else None,
        "token_reports": {typ: sum(r[typ] for r in calls if r[typ] is not None)
                          for typ in ("input_tokens", "output_tokens")},
        "token_samples": {typ: sum(r[typ] is not None for r in calls) for typ in ("input_tokens", "output_tokens")},
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-id", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output directory")
    manifest = json.loads(MANIFEST.read_bytes())
    inventory = corpus_inventory(args.base_id)
    if (Counter((item[0], item[1]) for item in inventory) !=
            Counter((row["filename"], row["sha256"]) for row in manifest)
            or sum(item[4] for item in inventory) != 839):
        raise SystemExit("Development corpus does not match the fixed 28 documents and 839 chunks")
    audited = {item["row"]["id"]: item["row"] for item in audit() if not item["errors"]}
    dev = [row for row in audited.values() if row["answerable"] == "true"]
    samples = [json.loads(line) for line in SAMPLES.read_text().splitlines() if line]
    if len(dev) != 48 or Counter(r["group"] for r in samples) != {r["group"]: 4 for r in samples} or len(samples) != 32:
        raise SystemExit("Development positives or controlled sample count mismatch")
    model_ids = model_digests()
    settings = get_settings()
    setup = {**provenance(), "started_at": datetime.now(timezone.utc).isoformat(), "purpose": "development_only",
             "base_id": args.base_id, "corpus": inventory, "manifest_sha256": digest(MANIFEST.read_bytes()),
             "candidate_version": dataset_version(load()[0]), "controlled_sha256": digest(SAMPLES.read_bytes()),
             "ollama_digests": model_ids, "top_k": 10, "prompt_version": query_rewrite.PROMPT_VERSION,
             "rewrite_config": {k: v for k, v in settings.model_dump().items() if k.startswith("query_rewrite_")}}
    args.output.mkdir(parents=True)
    (args.output / "provenance.json").write_text(json.dumps(setup, ensure_ascii=False, indent=2) + "\n")
    groups = {"m1_development": [], "controlled": []}
    with (args.output / "traces.jsonl").open("x") as stream:
        for item in [*dev, *samples]:
            group = "controlled" if "group" in item else "m1_development"
            target = (audited[item["evidence_ref"]] if item.get("retrieval_judged", True) else None) if group == "controlled" else item
            refs = tuple(query_rewrite.Subject.model_validate(row) for row in item.get("context", ()))
            trace = query_retrieval.compare(args.base_id, item["question"], 10, strategy="union",
                                            cross_encoder=True, subjects=refs, all_strategies=True)
            source = ({k: target[k] for k in ("id", "filename", "source_url", "source_sha256", "page",
                                             "source_start", "source_end")} if target else None)
            row = {"id": item["id"], "group": group, "controlled": item if group == "controlled" else None,
                   "target": source, "metrics": measure(trace, target), "trace": slim(trace)}
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.flush()
            groups[group].append(row)
            print(item["id"], trace["rewrite"]["validation_status"], trace["rewrite"]["fallback_reason"], flush=True)
    stable = (inventory == corpus_inventory(args.base_id) and model_ids == model_digests()
              and setup["candidate_version"] == dataset_version(load()[0])
              and setup["controlled_sha256"] == digest(SAMPLES.read_bytes()))
    (args.output / "summary.json").write_text(json.dumps(
        {"inputs_stable": stable, "groups": {key: summarize(rows) for key, rows in groups.items()}},
        ensure_ascii=False, indent=2) + "\n")
    if not stable:
        raise SystemExit("Experiment inputs changed; results are diagnostic only")


if __name__ == "__main__":
    main()
