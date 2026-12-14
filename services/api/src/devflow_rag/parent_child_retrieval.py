"""Child retrieval and hash-verified parent lookup for the opt-in playground."""
from hashlib import sha256
import json
from time import perf_counter

from fastapi import HTTPException
from sqlalchemy import select, text

from devflow_rag import knowledge, parent_child_chunking as pc, parent_child_index as index, retrieval_lab as lab
from devflow_rag.core.config import get_settings
from devflow_rag.core.database import SessionLocal
from devflow_rag.cross_encoder import RerankError, encoder
from devflow_rag.query_retrieval import ranked

SELECT = """
    SELECT c.id AS chunk_id, c.parent_id, s.document_id, d.filename,d.source_url,d.sha256,d.product,
           s.document_version AS product_version, NULLIF(c.page,0) AS page,c.start_offset AS source_start,
           c.end_offset AS source_end,c.content AS excerpt,c.content_hash,c.block_kind,c.split,p.section_path
    FROM pc_children c JOIN pc_sources s ON s.id=c.source_id
    JOIN pc_parents p ON p.id=c.parent_id
    JOIN documents d ON s.document_id=d.id AND d.sha256=s.source_hash
      AND d.product_version IS NOT DISTINCT FROM s.document_version
      AND d.product IS NOT DISTINCT FROM s.product
    WHERE s.profile_id=:profile AND d.id=ANY(:documents)
"""


def select_parents(base_id: int, profile_id: str, hits: list[dict], *, deadline=None) -> dict[str, dict]:
    if not hits:
        return {}
    ids = sorted({h["parent_id"] for h in hits})
    with SessionLocal() as db:
        if deadline is not None:
            knowledge._statement_timeout(db, deadline)
        parents = {r["parent_id"]: dict(r) for r in db.execute(text("""
            SELECT p.id AS parent_id, s.document_id,s.source_hash AS sha256,s.document_version,p.section_path,
                   NULLIF(p.page,0) AS page,p.start_offset AS source_start,p.end_offset AS source_end,
                   p.content AS excerpt,p.content_hash
            FROM pc_parents p JOIN pc_sources s ON p.source_id=s.id JOIN pc_profiles g ON s.profile_id=g.id
            WHERE g.id=:profile AND g.base_id=:base AND g.status='ready' AND p.id=ANY(:ids)
        """), {"base": base_id, "profile": profile_id, "ids": ids}).mappings()}
    if set(parents) != set(ids):
        raise HTTPException(409, "Missing parent in the selected profile")
    raw_text = {}
    for parent in parents.values():
        key = parent["document_id"], parent["page"]
        if key not in raw_text:
            raw_text[key] = knowledge.source_text(*key, base_id=base_id, **({"deadline": deadline} if deadline is not None else {}))
        source = raw_text[key]
        lo, hi = parent["source_start"], parent["source_end"]
        if (source["sha256"] != parent["sha256"] or source["text"][lo:hi] != parent["excerpt"]
                or sha256(parent["excerpt"].encode()).hexdigest() != parent["content_hash"]):
            raise HTTPException(409, "Parent no longer maps to its original source")
    for hit in hits:
        parent = parents[hit["parent_id"]]
        start = parent["source_start"]
        if (parent["excerpt"][hit["source_start"] - start:hit["source_end"] - start] != hit["excerpt"]
                or sha256(hit["excerpt"].encode()).hexdigest() != hit["content_hash"]):
            raise HTTPException(409, "Child no longer maps to its original source")
    return parents


def rerank_stage(question: str, candidates: list[dict], mode: str, top_k: int,
                 heading: bool = False, trace: bool = True, deadline=None, windows: bool = False) -> dict:
    settings = get_settings()
    pool = candidates[:settings.rerank_max_candidates]
    model_input = [{**hit, "excerpt": pc.embedding_text(hit["excerpt"], hit.get("section_path", []), heading)}
                   for hit in pool]
    started = perf_counter()
    try:
        reranked, model = encoder.rerank(question, model_input, len(pool), token_trace=trace, **({"deadline_at": deadline} if deadline is not None else {}),
                                       **({"windows": True} if windows else {}))
    except RerankError as exc:
        reranked = model_input if settings.rerank_allow_fallback else []
        model = {"executed": False, "reason": str(exc)}
    raw = {hit["chunk_id"]: hit["excerpt"] for hit in pool}
    for hit in reranked:
        actual = hit["excerpt"]
        hit["excerpt"] = raw[hit["chunk_id"]]
        prefix = len(actual) - len(hit["excerpt"])
        hit["rerank_heading_chars"] = prefix
        if model.get("token_trace") is not None:
            hit["token_trace"] = model["token_trace"][hit["pre_rerank_rank"] - 1]
    effective = mode if model["executed"] else mode.removesuffix("_cross_encoder") if reranked else None
    return {"hits": ranked(reranked[:top_k]), "candidates": ranked(reranked), "pool": ranked(pool),
            "model": model, "effective_mode": effective, "elapsed_ms": round((perf_counter() - started) * 1000, 2)}


def compare(base_id: int, profile_id: str, question: str, top_k: int, *, product: str | None = None,
            product_version: str | None = None, cross_encoder: bool = False, rerank_heading: bool = False,
            include_candidates: bool = False, dense_only: bool = False, query_vector=None,
            scope_question: str | None = None, deadline=None, windows: bool = False, hybrid_only: bool = False) -> dict:
    started = perf_counter()
    profile = index.require_profile(base_id, profile_id)
    knobs = {"product": product, "product_version": product_version}
    budget = min(lab.CANDIDATE_LIMIT, get_settings().rerank_max_candidates)
    with SessionLocal() as db:
        if deadline is not None:
            knowledge._statement_timeout(db, deadline)
        ids = db.scalars(select(knowledge.Document.id).where(
            *knowledge.search_scope(db, base_id, scope_question if scope_question is not None else question, **knobs))).all()
        params = {"profile": profile_id, "documents": ids, "limit": budget}
        timer = perf_counter()
        vector = query_vector if query_vector is not None else knowledge._embed([question], **({"timeout": knowledge._remaining(deadline)} if deadline is not None else {}))[0] if ids else None
        if deadline is not None:
            knowledge._statement_timeout(db, deadline)
        dense_sql = SELECT.replace("FROM pc_children", ",1-(c.embedding <=> CAST(:vector AS vector)) AS score FROM pc_children")
        dense = [dict(row) for row in db.execute(text(dense_sql + " ORDER BY score DESC,c.id LIMIT :limit"),
                                                 {**params, "vector": json.dumps(vector)}).mappings()] if ids else []
        dense_ms = round((perf_counter() - timer) * 1000, 2)
        timer = perf_counter()
        if deadline is not None:
            knowledge._statement_timeout(db, deadline)
        corpus = [dict(row) for row in db.execute(text(SELECT), params).mappings()] if ids and not dense_only else []
    for hit in corpus:
        hit["raw_excerpt"] = hit["excerpt"]
        hit["excerpt"] = pc.embedding_text(hit["excerpt"], hit["section_path"], profile["config"]["embedding_heading"])
    lexical = lab.bm25(question, corpus)[:budget]
    for hit in lexical:
        hit["excerpt"] = hit.pop("raw_excerpt")
    lexical_ms = round((perf_counter() - timer) * 1000, 2)
    timer = perf_counter()
    fused = lab.rrf(dense, lexical)[:budget] if not dense_only else []
    fusion_ms = round((perf_counter() - timer) * 1000, 2)
    stages = {}
    for mode, hits, elapsed in (("dense", dense, dense_ms), ("bm25", lexical, lexical_ms), ("rrf", fused, fusion_ms)):
        if dense_only and mode != "dense":
            continue
        stages[mode] = {"hits": ranked(hits[:top_k]), "candidates": ranked(hits), "pool": ranked(hits),
                        "effective_mode": mode, "elapsed_ms": elapsed}
    if cross_encoder:
        modes = [("hybrid_cross_encoder", fused)]
        if not hybrid_only:
            modes.insert(0, ("dense_cross_encoder", dense))
        for mode, hits in modes:
            stages[mode] = rerank_stage(scope_question if scope_question is not None else question,
                                        hits, mode, top_k, heading=rerank_heading, deadline=deadline, windows=windows)
    candidate_key = "candidates" if include_candidates else "hits"
    children = {hit["chunk_id"]: hit for stage in stages.values() for hit in stage[candidate_key]}
    parents = select_parents(base_id, profile_id, list(children.values()), **({"deadline": deadline} if deadline is not None else {}))
    for stage in stages.values():
        parent_ranks = {}
        for child in stage["hits"]:
            parent_ranks.setdefault(child["parent_id"], []).append(child["rank"])
        stage["parent_trace"] = [{"parent_id": key, "child_ranks": ranks} for key, ranks in parent_ranks.items()]
        if not include_candidates:
            del stage["candidates"], stage["pool"]
    return {"profile": profile, "question": question, "top_k": top_k, "filters": knobs, "stages": stages,
            "parents": parents, "candidate_limit": budget, "embedding_shared": query_vector is not None,
            "dense_scores": {hit["chunk_id"]: hit["score"] for hit in dense},
            "embedding_calls": int(vector is not None and query_vector is None),
            "rerank_heading": rerank_heading, "corpus_chunks": len(corpus) if not dense_only else None,
            "total_elapsed_ms": round((perf_counter() - started) * 1000, 2)}
