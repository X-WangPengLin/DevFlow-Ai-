from time import monotonic

import pytest

from devflow_rag import advanced_rag as rag, knowledge, query_rewrite


def evidence(content):
    return {"document_id":"doc", "page":None, "source_start":0,"source_end":len(content),
            "sha256":"original", "excerpt":content}


def claim(statement, refs=None):
    return rag.Claim(claim_id="C1", statement=statement, evidence_ids=refs or ["E1"])


def test_missing_citation_is_rejected_without_verifier(monkeypatch):
    def unexpected(*args, **kw):
        pytest.fail("unexpected I/O")
    monkeypatch.setattr(knowledge, "source_text", unexpected)
    result, trace = rag.verify(1,[claim("fact", ["E3"])],{},monotonic()+1)
    assert result["C1"]["status"]=="INVALID_CITATION" and not trace["called"]


def test_pc06_explicit_negation_blocks_positive_rollout(monkeypatch):
    text="Other updates, such as scaling the Deployment, do not trigger a rollout."
    monkeypatch.setattr(knowledge,"source_text",lambda *a,**kw:{"sha256":"original","text":text})
    result,trace=rag.verify(1,[claim("只有扩缩容才会触发 rollout。")],{"E1":evidence(text)},monotonic()+2)
    assert result["C1"]["status"]=="CONTRADICTED" and not trace["called"]
    assert not rag.literal_conflict("扩缩容不会触发 rollout。",text)


@pytest.mark.parametrize("quote,status", [("logs/error.log","SUPPORTED"),("invented log","INSUFFICIENT")])
def test_verifier_anchors_exact_substring(monkeypatch,quote,status):
    text="By default: logs/error.log."
    monkeypatch.setattr(knowledge,"source_text",lambda *a,**kw:{"sha256":"original","text":text})
    monkeypatch.setattr(rag,"structured",lambda *a,**kw:(rag.Verdict(judgments=[
        rag.Judgment(claim_id="C1",status="SUPPORTED",evidence_id="E1",quote=quote)]),{"called":True}))
    result,_=rag.verify(1,[claim("默认日志是 logs/error.log")],{"E1":evidence(text)},monotonic()+2)
    assert result["C1"]["status"]==status
    if status=="SUPPORTED":
        item=result["C1"]["quote_range"]
        assert text[item["source_start"]:item["source_end"]]==quote


def test_conservative_deadline_avoids_chat(monkeypatch):
    def unexpected(*args,**kw):
        pytest.fail("unexpected chat")
    monkeypatch.setattr(knowledge,"_ollama",unexpected)
    response,trace=rag.structured(rag.Answer,rag.GENERATOR,{},monotonic()-1,300)
    assert response is None and trace["reason"]=="deadline_exceeded" and not trace["called"]


def test_invalid_json_never_becomes_answer(monkeypatch):
    monkeypatch.setattr(knowledge,"_ollama",lambda *a,**kw:{"done":True,"message":{"content":"malformed"}})
    response,trace=rag.structured(rag.Answer,rag.GENERATOR,{},monotonic()+2,300)
    assert response is None and trace["reason"]=="invalid_structured_output"


def test_verified_subject_deterministic_and_ambiguous_stays_unmodified(monkeypatch):
    def unexpected(*args,**kw):
        pytest.fail("verified or ambiguous subjects should not need model")
    monkeypatch.setattr(knowledge,"_ollama",unexpected)
    subject=query_rewrite.Subject(reference_id="1",label="pod web namespace staging")
    result=query_rewrite.rewrite("它在哪？",(subject,),deterministic_subject=True)
    assert result["rewritten_query"].startswith("它在哪？") and result["calls"]==0
    assert "staging" in result["rewritten_query"]
    assert not query_rewrite.rewrite("它在哪？",(subject,subject),deterministic_subject=True)["rewrite_applied"]


def test_diagnosis_search_preserves_original_span_and_dense_score(monkeypatch):
    from devflow_rag import diagnosis_agent

    document_id = "3b82bd4f-77aa-4652-ae5e-3ef82400891a"
    identity = {"document_id": document_id, "page": None, "sha256": "a" * 64,
                "filename": "doc.md", "source_url": None, "product_version": "v1"}
    hit = {**identity, "chunk_id": "child", "product": "Kubernetes",
           "section_path": ["Pods", "Scheduling"], "score": 9.0}
    evidence_item = {**identity, "child_ids": ["child"], "excerpt": "CPU prerequisites.",
                     "source_start": 3, "source_end": 21, "score": 9.0}
    monkeypatch.setattr(rag, "retrieve", lambda *args, **kwargs: {
        "parents": {}, "selected_stage": "hybrid_cross_encoder", "embedding_calls": 1,
        "dense_scores": {"child": 0.72}, "stages": {
            "hybrid_cross_encoder": {"hits": [hit], "effective_mode": "hybrid_cross_encoder",
                                     "model": {"executed": True}}}})
    monkeypatch.setattr(diagnosis_agent.evidence_packing, "pack", lambda *args, **kwargs: {
        "evidence": [evidence_item], "budget": {"evidence_estimate": 11}})
    result = diagnosis_agent.invoke_tool("search_knowledge", {"query": "FailedScheduling"}, {
        "knowledge_base_id": 1, "advanced_profile_id": "pc-large", "operation_deadline": monotonic() + 10})
    assert result.retrieval["rerank_executed"]
    assert result.hits[0].heading == "Pods > Scheduling"
    assert result.hits[0].score == 0.72
    assert result.hits[0].source_start == 3 and result.hits[0].excerpt == "CPU prerequisites."
