"""Opt-in query reformulation, with the original query controlling retrieval scope."""
import hashlib
import json
from time import perf_counter

from devflow_rag import knowledge, query_rewrite, retrieval_lab as lab
from devflow_rag.core.config import get_settings
from devflow_rag.cross_encoder import RerankError, encoder


def ranked(hits: list[dict]) -> list[dict]:
    return [{**hit, "rank": rank} for rank, hit in enumerate(hits, 1)]


def merge_queries(original: list[dict], rewritten: list[dict], budget: int) -> list[dict]:
    combined = {}
    for label, hits in (("original_query_rank", original), ("rewritten_query_rank", rewritten)):
        for rank, hit in enumerate(hits, 1):
            key = (hit["document_id"], hit["chunk_id"])
            entry = combined.setdefault(key, {**hit, "score": 0.0})
            if label not in entry:
                entry[label] = rank
                entry["score"] += 1 / (lab.RRF_K + rank)
    return sorted(combined.values(), key=lambda hit: (-hit["score"], hit["chunk_id"]))[:budget]


def path(question: str, dense: list[dict], lexical: list[dict], top_k: int, budget: int,
         cross_encoder: bool) -> dict:
    started = perf_counter()
    dense = dense[:budget]
    result = {"dense": {"hits": ranked(dense[:top_k]), "pool": ranked(dense)}}
    fused = lab.rrf(dense, lexical[:budget])[:budget]
    result["rrf"] = ranked(fused)
    result["fusion_ms"] = round((perf_counter() - started) * 1000, 2)
    if not cross_encoder:
        return result
    started = perf_counter()
    try:
        hits, model = encoder.rerank(question, fused, len(fused))
    except RerankError as exc:
        config = get_settings()
        hits = fused if config.rerank_allow_fallback else []
        model = {"executed": False, "reason": str(exc), "model": config.rerank_model,
                 "revision": config.rerank_revision}
    result["hybrid_cross_encoder"] = {"hits": ranked(hits[:top_k]), "ranked": ranked(hits),
                                     "pool": ranked(fused), "model": model,
                                     "elapsed_ms": round((perf_counter() - started) * 1000, 2)}
    return result


def compare(base_id: int, question: str, top_k: int, *, strategy: query_rewrite.Strategy,
            product: str | None = None, product_version: str | None = None, cross_encoder: bool = False,
            subjects: tuple[query_rewrite.Subject, ...] = (), all_strategies: bool = False) -> dict:
    started = perf_counter()
    filters = {"product": product, "product_version": product_version}
    corpus = lab.load_corpus(base_id, question, **filters)
    corpus_ms = round((perf_counter() - started) * 1000, 2)
    budget = min(lab.CANDIDATE_LIMIT, get_settings().rerank_max_candidates)
    rewrite = (query_rewrite.rewrite(question, subjects) if strategy != "original" or all_strategies else
               {"original_query": question, "rewritten_query": None, "validation_status": "not_run",
                "rewrite_applied": False, "fallback_reason": None, "calls": 0, "elapsed_ms": 0})
    effective = strategy if rewrite["rewrite_applied"] else "original"
    rewritten = rewrite["rewritten_query"]
    queries = {}
    if effective in {"original", "union"} or all_strategies:
        queries["original"] = question
    if effective in {"rewrite", "union"} or (all_strategies and rewritten):
        queries["rewrite"] = rewritten
    branches = {}
    for name, query in queries.items():
        stage_started = perf_counter()
        dense = (knowledge.search(base_id, query, limit=budget, scope_query=question, **filters)
                 if corpus else [])
        dense_ms = round((perf_counter() - stage_started) * 1000, 2)
        stage_started = perf_counter()
        lexical = lab.bm25(query, corpus)[:budget]
        branches[name] = {"dense": ranked(dense), "bm25": ranked(lexical), "dense_ms": dense_ms,
                          "bm25_ms": round((perf_counter() - stage_started) * 1000, 2)}
    paths = {}
    requested = ("original", "rewrite", "union") if all_strategies else (strategy,)
    for name in requested:
        executed = name if rewrite["rewrite_applied"] else "original"
        if executed != name and executed in paths:
            paths[name] = {**paths[executed], "effective_strategy": executed}
            continue
        merge_started = perf_counter()
        if executed == "union":
            dense, lexical = (merge_queries(branches["original"][lane], branches["rewrite"][lane], budget)
                              for lane in ("dense", "bm25"))
            used = ["original", "rewrite"]
        else:
            dense, lexical = (branches[executed][lane] for lane in ("dense", "bm25"))
            used = [executed]
        merge_ms = round((perf_counter() - merge_started) * 1000, 2)
        paths[name] = {**path(question, dense, lexical, top_k, budget, cross_encoder),
                       "effective_strategy": executed, "merge_ms": merge_ms, "query_branches": used,
                       "dense_candidates": ranked(dense), "bm25_candidates": ranked(lexical)}
    return {"question": question, "top_k": top_k, "knowledge_base_id": base_id, "corpus_chunks": len(corpus),
            "filters": filters, "config": {"candidate_limit": budget, "rrf_k": lab.RRF_K,
                                           "bm25_k1": lab.K1, "bm25_b": lab.B},
            "corpus_sha256": hashlib.sha256(json.dumps(sorted(corpus, key=lambda r: r["chunk_id"]),
                                                        sort_keys=True).encode()).hexdigest(),
            "requested_strategy": strategy, "effective_strategy": effective,
            "rewrite": rewrite, "branches": branches, "paths": paths,
            "dense_attempts": len(branches) if corpus else 0, "bm25_attempts": len(branches),
            "corpus_load_ms": corpus_ms, "total_elapsed_ms": round((perf_counter() - started) * 1000, 2)}
