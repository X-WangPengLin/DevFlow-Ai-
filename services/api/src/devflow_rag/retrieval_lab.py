"""Read-only search comparison for the retrieval playground."""

import math
import re
import hashlib
import json
from collections import Counter
from time import perf_counter

from fastapi import HTTPException
from sqlalchemy import select

from devflow_rag import knowledge
from devflow_rag.cross_encoder import RerankError, encoder
from devflow_rag.core.config import get_settings

K1, B, RRF_K = 1.2, 0.75, 60
CANDIDATE_LIMIT = 30
CORPUS_LIMIT = 10_000
RERANK_LIMIT = 20
RERANK_WEIGHTS = {"term_coverage": 0.7, "ordered_pairs": 0.2, "rrf": 0.1}
DENSE_PROTECTED = 3


def tokenize(text: str) -> list[str]:
    tokens = []
    for term in re.findall(r"[a-z0-9]+(?:[._/-][a-z0-9]+)*|[\u3400-\u9fff]+", text.casefold()):
        if "\u3400" <= term[0] <= "\u9fff":
            tokens.extend([term] if len(term) == 1 else
                          [term[i:i + 2] for i in range(len(term) - 1)])
        else:
            tokens.append(term)
            if re.search(r"[._/-]", term):
                tokens.extend(re.split(r"[._/-]", term))
    return tokens


def bm25(question: str, corpus: list[dict]) -> list[dict]:
    terms = set(tokenize(question))
    frequencies = [Counter(tokenize(hit["excerpt"])) for hit in corpus]
    lengths = [sum(freq.values()) for freq in frequencies]
    average = sum(lengths) / len(lengths) if lengths else 0
    if not terms or not average:
        return []
    document_frequency = Counter(term for freq in frequencies for term in terms.intersection(freq))
    weights = {term: math.log1p((len(corpus) - count + 0.5) / (count + 0.5))
               for term, count in document_frequency.items()}
    hits = []
    for hit, freq, length in zip(corpus, frequencies, lengths):
        normalization = K1 * (1 - B + B * length / average)
        score = sum(weights[term] * freq[term] * (K1 + 1) / (freq[term] + normalization)
                    for term in sorted(terms.intersection(freq)))
        if score:
            hits.append({**hit, "score": score})
    return sorted(hits, key=lambda hit: (-hit["score"], hit["chunk_id"]))[:CANDIDATE_LIMIT]


def rrf(dense: list[dict], lexical: list[dict]) -> list[dict]:
    combined: dict[int, dict] = {}
    for name, hits in (("dense_rank", dense), ("bm25_rank", lexical)):
        for rank, hit in enumerate(hits, 1):
            entry = combined.setdefault(hit["chunk_id"], {**hit, "score": 0.0})
            if name not in entry:
                entry[name] = rank
                entry["score"] += 1 / (RRF_K + rank)
    return sorted(combined.values(), key=lambda hit: (-hit["score"], hit["chunk_id"]))


def rerank(question: str, fused: list[dict]) -> list[dict]:
    tokens = tokenize(question)
    terms = set(tokens)
    pairs = set(zip(tokens, tokens[1:]))
    results = []
    for rank, hit in enumerate(fused[:RERANK_LIMIT], 1):
        excerpt = tokenize(hit["excerpt"])
        coverage = len(terms.intersection(excerpt)) / len(terms) if terms else 0.0
        ordered = len(pairs.intersection(zip(excerpt, excerpt[1:]))) / len(pairs) if pairs else 0.0
        parts = {"term_coverage": coverage, "ordered_pairs": ordered, "rrf": hit["score"] / fused[0]["score"]}
        score = sum(RERANK_WEIGHTS[key] * value for key, value in parts.items())
        results.append({**hit, "rrf_rank": rank, "score": score, "score_components": parts})
    return sorted(results, key=lambda hit: (-hit["score"], hit["rrf_rank"]))


def guarded_rrf(dense: list[dict], fused: list[dict]) -> list[dict]:
    """Keep the first Dense hits, then append the remaining hits in RRF order."""
    fused_by_id = {hit["chunk_id"]: hit for hit in fused}
    protected = [fused_by_id[hit["chunk_id"]] for hit in dense[:DENSE_PROTECTED]]
    protected_ids = {hit["chunk_id"] for hit in protected}
    return ([{**hit, "protected": True} for hit in protected] +
            [{**hit, "protected": False} for hit in fused if hit["chunk_id"] not in protected_ids])


def facets(base_id: int) -> list[dict]:
    with knowledge.SessionLocal() as session:
        if session.get(knowledge.KnowledgeBase, base_id) is None:
            raise HTTPException(404, "知识库不存在")
        doc = knowledge.Document
        rows = session.execute(select(doc.product, doc.product_version)
                               .where(*knowledge.search_scope(session, base_id, ""))
                               .distinct().order_by(doc.product, doc.product_version))
        return [{"product": product, "version": version} for product, version in rows]


def load_corpus(base_id: int, question: str, **filters) -> list[dict]:
    with knowledge.SessionLocal() as session:
        if session.get(knowledge.KnowledgeBase, base_id) is None:
            raise HTTPException(404, "知识库不存在")
        chunk, doc = knowledge.Chunk, knowledge.Document
        statement = (select(chunk.id.label("chunk_id"), doc.id.label("document_id"), doc.filename,
                            doc.source_url, doc.sha256, doc.product, doc.product_version,
                            chunk.heading, chunk.page, chunk.content.label("excerpt"),
                            chunk.source_start, chunk.source_end)
                     .join(doc, chunk.document_id == doc.id)
                     .where(*knowledge.search_scope(session, base_id, question, **filters))
                     .limit(CORPUS_LIMIT + 1))
        corpus = [dict(row) for row in session.execute(statement).mappings()]
    if len(corpus) > CORPUS_LIMIT:
        raise HTTPException(422, f"当前实验室最多比较 {CORPUS_LIMIT} 个片段，请选择较小的知识库")
    return corpus


def compare(base_id: int, question: str, top_k: int, *, product: str | None = None,
            product_version: str | None = None, cross_encoder: bool = False,
            include_candidates: bool = False) -> dict:
    overall_start = perf_counter()
    filters = {"product": product, "product_version": product_version}
    started = perf_counter()
    corpus = load_corpus(base_id, question, **filters)
    lexical = bm25(question, corpus)
    lexical_ms = (perf_counter() - started) * 1000
    started = perf_counter()
    dense = knowledge.search(base_id, question, limit=CANDIDATE_LIMIT, **filters) if corpus else []
    dense_ms = (perf_counter() - started) * 1000
    started = perf_counter()
    fused = rrf(dense, lexical)
    fusion_ms = (perf_counter() - started) * 1000
    started = perf_counter()
    reranked = rerank(question, fused)
    rerank_ms = (perf_counter() - started) * 1000
    started = perf_counter()
    guarded = guarded_rrf(dense, fused)
    guarded_ms = (perf_counter() - started) * 1000
    stages = {}
    dense_meta = {hit["chunk_id"]: (rank, hit["score"]) for rank, hit in enumerate(dense, 1)}
    bm25_meta = {hit["chunk_id"]: (rank, hit["score"]) for rank, hit in enumerate(lexical, 1)}
    rrf_meta = {hit["chunk_id"]: (rank, hit["score"]) for rank, hit in enumerate(fused, 1)}

    def ranked(hits):
        result = []
        for rank, hit in enumerate(hits, 1):
            item = {**hit, "rank": rank}
            for name, metadata in (("dense", dense_meta), ("bm25", bm25_meta), ("rrf", rrf_meta)):
                item[f"{name}_rank"], item[f"{name}_score"] = metadata.get(hit["chunk_id"], (None, None))
            item.setdefault("rerank_score", None)
            item["rerank_rank"] = rank if item["rerank_score"] is not None else None
            result.append(item)
        return result

    def stage(name, hits, elapsed, pool, **meta):
        stages[name] = {"elapsed_ms": round(elapsed, 2), "hits": ranked(hits[:top_k]),
                        "candidate_count": len(pool), **meta}
        if include_candidates:
            stages[name]["candidates"] = ranked(hits)
            stages[name]["pool"] = ranked(pool)

    for name, hits, elapsed in (("dense", dense, dense_ms), ("bm25", lexical, lexical_ms),
                                ("rrf", fused, fusion_ms), ("rerank", reranked, rerank_ms),
                                ("guarded_rrf", guarded, guarded_ms)):
        upstream_ms = 0 if name in {"dense", "bm25"} else dense_ms + lexical_ms
        if name in {"rerank", "guarded_rrf"}:
            upstream_ms += fusion_ms
        stage(name, hits, elapsed, hits, total_ms=round(upstream_ms + elapsed, 2),
              requested_mode=name, effective_mode=name, rerank_executed=False, degraded=False, degradation_reason=None)
    if cross_encoder:
        settings = get_settings()
        for base_mode, pool, upstream in (("dense", dense, dense_ms),
                                         ("rrf", fused, dense_ms + lexical_ms + fusion_ms)):
            mode = "dense_cross_encoder" if base_mode == "dense" else "hybrid_cross_encoder"
            started = perf_counter()
            budgeted = pool[:settings.rerank_max_candidates]
            try:
                hits, model = encoder.rerank(question, pool, len(budgeted))
                reason = model.get("reason")
                effective = mode if model["executed"] else base_mode
                executed = model["executed"]
            except RerankError as exc:
                reason = str(exc)
                effective = base_mode if settings.rerank_allow_fallback else None
                hits = pool if effective else []
                model = {"model": settings.rerank_model, "revision": settings.rerank_revision}
                executed = False
            elapsed = (perf_counter() - started) * 1000
            stage(mode, hits, elapsed, budgeted, total_ms=round(upstream + elapsed, 2),
                  input_candidate_count=len(pool), requested_mode=mode, effective_mode=effective,
                  rerank_executed=executed, degraded=not executed and bool(pool),
                  degradation_reason=reason, model=model)
    corpus_bytes = json.dumps(sorted(corpus, key=lambda hit: hit["chunk_id"]), sort_keys=True).encode()
    return {"question": question, "knowledge_base_id": base_id, "top_k": top_k, "corpus_chunks": len(corpus),
            "corpus_documents": sorted({hit["filename"] for hit in corpus}),
            "filters": filters, "corpus_sha256": hashlib.sha256(corpus_bytes).hexdigest(),
            "config": {"candidate_limit": CANDIDATE_LIMIT, "bm25_k1": K1, "bm25_b": B, "rrf_k": RRF_K,
                       "embedding_model": get_settings().embedding_model, "rerank_method": "heuristic-v1",
                       "rerank_limit": RERANK_LIMIT, "rerank_weights": RERANK_WEIGHTS,
                       "guarded_rrf_dense_protected": DENSE_PROTECTED},
            "total_elapsed_ms": round((perf_counter() - overall_start) * 1000, 2), "stages": stages}
