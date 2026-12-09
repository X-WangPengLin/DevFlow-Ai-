"""Run source-span parent/child development experiments against an isolated restored corpus."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from sqlalchemy import text

from evaluate_e01 import provenance
from evaluate_r01 import percentile
from devflow_rag import knowledge, parent_child_chunking as pc, parent_child_index as index
from devflow_rag import parent_child_retrieval as retrieval, retrieval_lab
from devflow_rag.core.database import SessionLocal, engine
from devflow_rag.m1_candidate_audit import HISTORICAL_MISSES, MANIFEST, ROOT, audit, dataset_version, load

SAMPLES = ROOT / "datasets/v11-parent-child-development.jsonl"
TOP_K = 10
TOP_5 = 5
CE_MODES = ("dense_cross_encoder", "hybrid_cross_encoder")


def overlaps(hit, source):
    return (hit["document_id"] == source["document_id"] and hit["sha256"] == source["sha256"]
            and hit.get("product_version", hit.get("document_version")) == source["document_version"]
            and hit["page"] == source["page"] and hit["source_start"] is not None
            and hit["source_start"] < source["end"] and hit["source_end"] > source["start"])


def supports(hit, source):
    return overlaps(hit, source) and hit["source_start"] <= source["start"] and hit["source_end"] >= source["end"]


def covered(hits, sources):
    return sum(any(supports(hit, source) for hit in hits) for source in sources)


def metrics(stage, parents, sources):
    hits, pool = stage["candidates"], stage["pool"]
    top = hits[:TOP_5]
    child_rank = next((hit["rank"] for hit in hits if covered([hit], sources)), None)
    historical = next((hit["rank"] for hit in hits if any(overlaps(hit, source) for source in sources)), None)
    seen_parents = list({h["parent_id"]: parents[h["parent_id"]] for h in top if h.get("parent_id") in parents}.values())
    traces = []
    for hit in hits:
        token = hit.get("token_trace")
        relevant = [s for s in sources if overlaps(hit, s)]
        if token and relevant:
            shift = hit.get("rerank_heading_chars", 0)
            last = token["passage_last_offset"]
            first = token["passage_first_offset"]
            kept_start = hit["source_start"] + max(0, (first or 0) - shift)
            kept_end = hit["source_start"] + max(0, (last or 0) - shift)
            traces.append({"chunk_id": hit["chunk_id"], "before": hit["pre_rerank_rank"],
                           "after": hit["rank"], "score": hit["rerank_score"], "prefix_chars": shift,
                           "excerpt_chars": len(hit["excerpt"]), "retained_source_bounds": [kept_start, kept_end],
                           "complete_source": any(supports(hit, source) for source in relevant),
                           "target_lost_at_token_boundary": any(
                               supports(hit, source) and (first is None or last is None
                                   or source["start"] < kept_start or source["end"] > kept_end)
                               for source in relevant), **token})
    return {"rank": child_rank, "overlap_rank": historical, "candidate_spans": covered(pool, sources),
            "child_spans_at_5": covered(top, sources), "parent_spans_at_5": covered(seen_parents, sources),
            "parent_only_spans_at_5": sum(covered(seen_parents, [s]) > covered(top, [s]) for s in sources),
            "required_spans": len(sources), "traces": traces}


def structure(docs, output):
    report = []
    six_spans = {}
    dev_rows = {row["id"]: row for row in load()[0]}
    for doc in docs:
        raw = Path(doc["stored_path"]).read_bytes()
        assert sha256(raw).hexdigest() == doc["sha256"]
        pages = dict(pc.pages(doc["filename"], raw))
        parts = knowledge._chunks(doc["filename"], raw)
        spans = knowledge._locate_parts(doc["filename"], raw, parts)
        assert all(pages[page or 0][start:end] == content for (_, page, content), (start, end) in zip(parts, spans, strict=True))
        kinds, levels, markdown_heading_levels = Counter(), Counter(), Counter()
        sections = 0
        for page, original in pages.items():
            for path, blocks in pc.sections(original, markdown=page == 0):
                sections += 1
                if path:
                    levels[len(path)] += 1
                kinds.update(b.kind for b in blocks)
                for block in blocks:
                    if block.kind == "heading":
                        lines = original[block.start:block.end].splitlines()
                        atx = pc.ATX.match(lines[0])
                        level = len(atx[1]) if atx else (1 if lines[-1].lstrip().startswith("=") else 2)
                        markdown_heading_levels[level] += 1
        entries = list(zip(parts, spans, strict=True))
        overlap = sum(max(0, left[1][1] - right[1][0]) for left, right in zip(entries, entries[1:])
                      if left[0][1] == right[0][1])
        chars = sum(map(len, pages.values()))
        report.append({"filename": doc["filename"], "sha256": doc["sha256"], "format": Path(doc["filename"]).suffix,
                       "sections": sections, "heading_path_depth": dict(levels),
                       "markdown_heading_levels": dict(markdown_heading_levels), "structure_counts": dict(kinds),
                       "chars": chars, "estimated_tokens_at_4_chars": round(chars / 4),
                       "flat_chunks": len(parts), "flat_chars": index.distribution([len(x[2]) for x in parts]),
                       "flat_overlap_chars": overlap, "exact_span_mappings": len(spans)})
        for key in HISTORICAL_MISSES:
            row = dev_rows[key]
            if row["filename"] != doc["filename"]:
                continue
            lo, hi = int(row["source_start"]), int(row["source_end"])
            matches = [(heading, start, end) for (heading, _, _), (start, end) in zip(parts, spans, strict=True)
                       if start < hi and end > lo]
            blocks = [{"path": path, "kind": b.kind, "start": b.start, "end": b.end}
                      for path, items in pc.sections(pages[0], markdown=True)
                      for b in items if b.start < hi and b.end > lo]
            six_spans[key] = {"target": [lo, hi], "flat_spans": matches, "natural_blocks": blocks,
                              "version": doc["product_version"], "target_excerpt": pages[0][lo:hi]}
    output.write_text(json.dumps({"documents": report, "six_historical": six_spans}, ensure_ascii=False, indent=2) + "\n")


def flat_hits(base, question, vector):
    chunk, doc = knowledge.Chunk, knowledge.Document
    from sqlalchemy import select
    distance = chunk.embedding.cosine_distance(vector)
    with SessionLocal() as db:
        return [dict(row) for row in db.execute(select(
            chunk.id.label("chunk_id"), doc.id.label("document_id"), doc.filename, doc.sha256, doc.product_version,
            chunk.page, chunk.source_start, chunk.source_end, chunk.content.label("excerpt"),
            (1 - distance).label("score")).join(doc, doc.id == chunk.document_id).where(
                *knowledge.search_scope(db, base, question))
            .order_by(distance, chunk.id).limit(30)).mappings()]


def flat_stage(hits):
    return {"candidates": retrieval.ranked(hits), "hits": retrieval.ranked(hits[:TOP_K]), "pool": retrieval.ranked(hits)}


def summary(rows):
    n = len(rows)
    multi = [r for r in rows if r["required_spans"] > 1]
    return {"n": n, "hit_at_5": sum(0 < (r["rank"] or 0) <= TOP_5 for r in rows),
            "overlap_hit_at_5": sum(0 < (r["overlap_rank"] or 0) <= TOP_5 for r in rows),
            "mrr_at_10": round(sum(1 / r["rank"] for r in rows if 0 < (r["rank"] or 0) <= TOP_K) / n, 4),
            "candidate_coverage": sum(bool(r["candidate_spans"]) for r in rows),
            "child_cover": sum(bool(r["child_spans_at_5"]) for r in rows), "parent_cover": sum(bool(r["parent_spans_at_5"]) for r in rows),
            "parent_only_questions": sum(bool(r["parent_only_spans_at_5"]) for r in rows),
            "multi": len(multi), "child_all_multi": sum(r["child_spans_at_5"] == r["required_spans"] for r in multi),
            "parent_all_multi": sum(r["parent_spans_at_5"] == r["required_spans"] for r in multi),
            "target_cut": sum(any(t["target_lost_at_token_boundary"] for t in r["traces"]) for r in rows),
            "target_traced": sum(any(t["complete_source"] for t in r["traces"]) for r in rows),
            "stage_ms_p50_p95": [median([r["ms"] for r in rows]), percentile([r["ms"] for r in rows])]}


def slim(value):
    if isinstance(value, dict):
        return {k: (sha256(v.encode()).hexdigest() if k == "excerpt" else slim(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [slim(v) for v in value]
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-id", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    base = args.base_id
    out = args.output
    docs = index.document_rows(base)
    manifest = json.loads(MANIFEST.read_text())
    assert Counter((d["filename"], d["sha256"]) for d in docs) == Counter((r["filename"], r["sha256"]) for r in manifest)
    profiles = {p["name"]: p for p in index.list_profiles(base) if not p["config"]["documents"]}
    assert set(profiles) == set(pc.PROFILES)
    known = {item["row"]["id"]: item["row"] for item in audit() if not item["errors"] and item["row"]["answerable"] == "true"}
    assert len(known) == 48
    controlled = [json.loads(s) for s in SAMPLES.read_text().splitlines()]
    assert len(controlled) == 24 and len({r["group"] for r in controlled}) == 6 and all(v == 4 for v in Counter(r["group"] for r in controlled).values())
    tagged = {d["filename"]: d for d in docs}

    def source(key):
        row = known[key]
        doc = tagged[row["filename"]]
        assert doc["sha256"] == row["source_sha256"]
        return {"id": key, "document_id": doc["id"], "document_version": doc["product_version"], "sha256": row["source_sha256"],
                "page": int(row["page"]) if row["page"] else None, "start": int(row["source_start"]), "end": int(row["source_end"])}

    out.mkdir(parents=True)
    initial = {"corpus_hash": index.corpus_fingerprint(docs), "models": index.model_fingerprint(),
               "dataset_version": dataset_version(load()[0]), "samples_sha": sha256(SAMPLES.read_bytes()).hexdigest(),
               "base": base, "profiles": profiles, "top_k": TOP_K, "pool": 30, "rewrite": False,
               "database": engine.url.database}
    (out / "provenance.json").write_text(json.dumps({**provenance(), **initial}, ensure_ascii=False, default=str, indent=2))
    structure(docs, out / "structure.json")
    screen = {name: [] for name in ("flat", *profiles)}
    vectors = {}
    from time import perf_counter
    with (out / "dense.jsonl").open("x") as data:
        for key, row in known.items():
            question, targets = row["question"], [source(key)]
            vector = vectors[key] = knowledge._embed([question])[0]
            start = perf_counter()
            flat = flat_stage(flat_hits(base, question, vector))
            score = {**metrics(flat, {}, targets), "ms": (perf_counter() - start) * 1000}
            screen["flat"].append(score)
            results = {"flat": {"metrics": score, "stage": slim(flat)}}
            for name, profile in profiles.items():
                pc_result = retrieval.compare(base, profile["id"], question, TOP_K, dense_only=True, include_candidates=True, query_vector=vector)
                stage = pc_result["stages"]["dense"]
                score = {**metrics(stage, pc_result["parents"], targets), "ms": stage["elapsed_ms"]}
                screen[name].append(score)
                results[name] = {"metrics": score, "stage": slim(stage), "parents": slim(pc_result["parents"])}
            data.write(json.dumps({"id": key, "question": question, "targets": targets, "results": results}, ensure_ascii=False) + "\n")
            data.flush()
            print("dense", key, flush=True)
    screen_result = {name: summary(rows) for name, rows in screen.items()}
    selected = max(profiles, key=lambda name: (screen_result[name]["hit_at_5"], screen_result[name]["mrr_at_10"],
                                                -profiles[name]["stats"]["children"]))
    (out / "dense-summary.json").write_text(json.dumps({"selected": selected, "results": screen_result}, indent=2))
    result = {}
    with (out / "rerank.jsonl").open("x") as data:
        jobs = [{"id": key, "question": row["question"], "refs": [key]} for key, row in known.items()] + controlled
        for item in jobs:
            key, question = item["id"], item["question"]
            subset = "controlled" if key.startswith("PC-") else "development"
            targets = [source(ref) for ref in item["refs"]]
            vector = vectors[key] if key in vectors else knowledge._embed([question])[0]
            base_dense = flat_hits(base, question, vector)
            base_lexical = retrieval_lab.bm25(question, retrieval_lab.load_corpus(base, question))
            strategy = {"flat": ({"dense_cross_encoder": retrieval.rerank_stage(question, base_dense, "dense_cross_encoder", TOP_K),
                                  "hybrid_cross_encoder": retrieval.rerank_stage(question, retrieval_lab.rrf(base_dense, base_lexical)[:30],
                                                                                 "hybrid_cross_encoder", TOP_K)}, {})}
            for heading in (False, True) if subset == "controlled" else (False,):
                actual = retrieval.compare(base, profiles[selected]["id"], question, TOP_K,
                                           cross_encoder=True, include_candidates=True, query_vector=vector, rerank_heading=heading)
                strategy[selected + ("+title" if heading else "")] = (actual["stages"], actual["parents"])
            record = {}
            for name, (stages, parents) in strategy.items():
                values = {}
                for mode in CE_MODES:
                    stage = stages[mode]
                    if stage["pool"] and not stage["model"]["executed"]:
                        raise ValueError(f"Real Cross-Encoder did not execute: {key}/{name}/{mode}")
                    score = {**metrics(stage, parents, targets), "ms": stage["elapsed_ms"]}
                    values[mode] = score
                    result.setdefault(subset, {}).setdefault(name + "/" + mode, []).append(score)
                record[name] = {"metrics": values, "stages": slim(stages), "parents": slim(parents)}
            data.write(json.dumps({"id": key, "question": question, "targets": targets, "design": item,
                                   "results": record}, ensure_ascii=False) + "\n")
            data.flush()
            print("rerank", key, flush=True)
    assert initial["corpus_hash"] == index.corpus_fingerprint(index.document_rows(base))
    assert initial["models"] == index.model_fingerprint()
    assert initial["dataset_version"] == dataset_version(load()[0]) and initial["samples_sha"] == sha256(SAMPLES.read_bytes()).hexdigest()
    (out / "rerank-summary.json").write_text(json.dumps(
        {key: {name: summary(rows) for name, rows in values.items()} for key, values in result.items()}, indent=2))


if __name__ == "__main__":
    main()
