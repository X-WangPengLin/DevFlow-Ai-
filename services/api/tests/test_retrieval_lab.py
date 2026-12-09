from devflow_rag.retrieval_lab import bm25, guarded_rrf, rerank, rrf


def test_bm25_matches_technical_identifiers_and_chinese() -> None:
    corpus = [
        {"chunk_id": 1, "excerpt": "容器网络相关配置"},
        {"chunk_id": 2, "excerpt": "CrashLoopBackOff 排查失败容器"},
        {"chunk_id": 3, "excerpt": "spec.selector 配置"},
    ]
    assert [hit["chunk_id"] for hit in bm25("CrashLoopBackOff", corpus)] == [2]
    assert [hit["chunk_id"] for hit in bm25("spec.selector", corpus)] == [3]
    assert [hit["chunk_id"] for hit in bm25("容器网络", corpus)] == [1, 2]
    assert bm25("unmatched", corpus) == []


def test_rrf_keeps_both_ranks_and_deduplicates_chunks() -> None:
    dense = [{"chunk_id": 1, "score": 0.9}, {"chunk_id": 2, "score": 0.2}]
    lexical = [{"chunk_id": 2, "score": 12.0}, {"chunk_id": 3, "score": 11.0}]
    hits = rrf(dense, lexical)
    assert [hit["chunk_id"] for hit in hits] == [2, 1, 3]
    assert hits[0]["dense_rank"] == 2 and hits[0]["bm25_rank"] == 1
    assert dense[1]["score"] == 0.2


def test_rerank_prefers_full_ordered_command_and_retains_prior_rank() -> None:
    fused = [
        {"chunk_id": 1, "excerpt": "kubectl get deployments", "score": 0.03},
        {"chunk_id": 2, "excerpt": "kubectl rollout status deployment/demo", "score": 0.02},
    ]
    hits = rerank("kubectl rollout status", fused)
    assert [hit["chunk_id"] for hit in hits] == [2, 1]
    assert hits[0]["rrf_rank"] == 2
    assert hits[0]["score_components"]["ordered_pairs"] == 1.0


def test_guarded_rrf_keeps_dense_head_and_includes_keyword_candidates() -> None:
    dense = [{"chunk_id": key, "score": 0.5} for key in (1, 2, 3, 4)]
    lexical = [{"chunk_id": key, "score": 10.0} for key in (4, 5, 2)]
    fused = rrf(dense, lexical)
    hits = guarded_rrf(dense, fused)
    assert [hit["chunk_id"] for hit in hits] == [1, 2, 3, 4, 5]
    assert [hit["protected"] for hit in hits] == [True, True, True, False, False]
    assert guarded_rrf([], rrf([], lexical))[0]["chunk_id"] == 4
