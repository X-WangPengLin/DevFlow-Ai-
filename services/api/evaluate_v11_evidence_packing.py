"""Compare three evidence selection modes on fixed V11-03 development examples."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from urllib.request import urlopen

from evaluate_e01 import provenance
from evaluate_r01 import percentile
from evaluate_v11_parent_child import SAMPLES, covered
from devflow_rag import evidence_packing as packing, knowledge, packed_answer, parent_child_index as index
from devflow_rag.core.config import get_settings
from devflow_rag.m1_candidate_audit import audit

MODES = ("child", "parent", "packed")


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    multi = [r for r in rows if r["required_spans"] > 1]
    actual_input = [r["generation"]["input_tokens"] for r in rows if r["generation"]["input_tokens"] is not None]
    actual_output = [r["generation"]["output_tokens"] for r in rows if r["generation"]["output_tokens"] is not None]
    times = [r["total_ms"] for r in rows]
    return {"n": n, "source_any": sum(r["covered_spans"] > 0 for r in rows),
            "source_all": sum(r["covered_spans"] == r["required_spans"] for r in rows),
            "multi_n": len(multi), "multi_all": sum(r["covered_spans"] == r["required_spans"] for r in multi),
            "answers_with_valid_citations": sum(r["answerable"] for r in rows),
            "answers_citing_all_target_spans": sum(r["cited_target_spans"] == r["required_spans"] for r in rows),
            "trace_citations_verified": sum(r["citation_readback"] for r in rows if r["answerable"]),
            "retained_children": sum(r["retained_children"] for r in rows),
            "total_children": sum(r["total_children"] for r in rows),
            "removed_duplicate_chars": sum(r["pack"]["estimated_duplicate_chars_removed"] for r in rows),
            "pack_chars_median": median(r["pack"]["char_count"] for r in rows),
            "estimated_evidence_median": median(r["pack"]["budget"]["evidence_estimate"] for r in rows),
            "actual_input_median": median(actual_input) if actual_input else None,
            "actual_output_median": median(actual_output) if actual_output else None,
            "actual_input_samples": len(actual_input), "actual_output_samples": len(actual_output),
            "packing_p50_ms": median(r["pack"]["elapsed_ms"] for r in rows),
            "total_p50_p95_ms": [median(times), percentile(times)],
            "reasons": Counter(r["reason"] or "answered" for r in rows)}


def model_identity() -> dict:
    settings = get_settings()
    with urlopen(settings.ollama_url.rstrip("/") + "/api/tags", timeout=5) as response:
        models = {item["name"]: item["digest"] for item in json.load(response)["models"]}
    return {name: models[name] for name in (settings.chat_model, settings.embedding_model)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-id", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    candidates = [json.loads(line) for line in SAMPLES.read_text().splitlines()]
    by_group = Counter()
    samples = []
    for sample in candidates:
        if by_group[sample["group"]] < 3:
            samples.append(sample)
            by_group[sample["group"]] += 1
    assert len(samples) == 18 and len(by_group) == 6
    profile = next(p for p in index.list_profiles(args.base_id) if p["name"] == "pc-large" and not p["config"]["documents"])
    docs = {d["filename"]: d for d in index.document_rows(args.base_id)}
    audited = {item["row"]["id"]: item["row"] for item in audit() if not item["errors"]}
    budget = packing.Budget(evidence=4200)
    args.output.mkdir(parents=True)
    models = model_identity()
    (args.output / "provenance.json").write_text(json.dumps(
        {**provenance(), "model_digests": models, "profile": profile, "budget": vars(budget),
         "top_k": 5, "stage": "dense", "sample_ids": [r["id"] for r in samples],
         "samples_sha256": sha256(SAMPLES.read_bytes()).hexdigest(), "purpose": "development_only"},
        ensure_ascii=False, indent=2, default=str))
    results = {mode: [] for mode in MODES}
    with (args.output / "traces.jsonl").open("x") as output:
        for i, sample in enumerate(samples):
            retrieved = packed_answer.retrieve(args.base_id, profile["id"], sample["question"], 5)
            child = retrieved["stages"]["dense"]["hits"]
            sources = []
            for key in sample["refs"]:
                row = audited[key]
                doc = docs[row["filename"]]
                assert doc["sha256"] == row["source_sha256"]
                sources.append({"document_id": doc["id"], "document_version": doc["product_version"],
                                "sha256": doc["sha256"], "page": int(row["page"]) if row["page"] else None,
                                "start": int(row["source_start"]), "end": int(row["source_end"])})
            arms = {}
            for mode in MODES[i % 3:] + MODES[:i % 3]:
                result = packed_answer.generate(retrieved, mode, budget)
                result["covered_spans"] = covered(result["pack"]["evidence"], sources)
                result["cited_target_spans"] = covered(result["citations"], sources)
                result["required_spans"] = len(sources)
                result["total_children"] = len(child)
                result["retained_children"] = len(result["pack"]["retained_child_ids"])
                result["total_ms"] = round(retrieved["total_elapsed_ms"] + result["elapsed_ms"], 2)
                citations = {e["evidence_id"] for e in result["pack"]["evidence"]}
                readbacks = []
                for citation in result["citations"]:
                    raw = knowledge.source_text(citation["document_id"], citation["page"], base_id=args.base_id)
                    assert citation["evidence_id"] in citations
                    readbacks.append(raw["sha256"] == citation["sha256"] and
                                     raw["text"][citation["source_start"]:citation["source_end"]] == citation["excerpt"])
                result["citation_readback"] = all(readbacks)
                arms[mode] = result
                results[mode].append(result)
                print(sample["id"], mode, result["covered_spans"], result["reason"] or "answerable", flush=True)
            output.write(json.dumps({"sample": sample, "ground_truth": sources, "retrieval": retrieved, "arms": arms},
                                    ensure_ascii=False, default=str) + "\n")
            output.flush()
    assert model_identity() == models and next(p for p in index.list_profiles(args.base_id) if p["id"] == profile["id"]) == profile
    (args.output / "summary.json").write_text(json.dumps({key: summarize(rows) for key, rows in results.items()},
                                                        ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
