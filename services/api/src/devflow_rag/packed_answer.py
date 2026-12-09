"""Explicit opt-in Qwen answer using only the final verified evidence pack."""
from time import perf_counter
from urllib.error import URLError

from devflow_rag import evidence_packing as packing, knowledge, parent_child_retrieval, query_rewrite
from devflow_rag.core.config import get_settings

REFUSAL = {"answer": "当前知识库中没有足够证据回答这个问题。", "citations": [], "answerable": False}


def retrieve(base_id: int, profile_id: str, question: str, top_k: int, *, rewrite: bool = False,
             product: str | None = None, product_version: str | None = None, cross_encoder: bool = False,
             rerank_heading: bool = False) -> dict:
    rewrite_result = query_rewrite.rewrite(question) if rewrite else None
    query = (rewrite_result["rewritten_query"] or question) if rewrite_result else question
    result = parent_child_retrieval.compare(base_id, profile_id, query, top_k, product=product,
                                            product_version=product_version, cross_encoder=cross_encoder,
                                            rerank_heading=rerank_heading, dense_only=not cross_encoder,
                                            scope_question=question)
    result["original_question"] = question
    result["rewrite"] = rewrite_result
    result["selected_stage"] = "hybrid_cross_encoder" if cross_encoder else "dense"
    return result


def generate(retrieval: dict, mode: packing.Mode, budget: packing.Budget, *, timeout: float = 45) -> dict:
    started = perf_counter()
    stage = retrieval["stages"][retrieval["selected_stage"]]
    packed = packing.pack(retrieval["original_question"], stage["hits"], retrieval["parents"], mode, budget)
    payload = {"model": get_settings().chat_model, "stream": False, "think": False,
               "options": {"num_ctx": budget.context, "num_predict": budget.output, "seed": 42, "temperature": 0},
               "messages": [{"role": "system", "content": packing.SYSTEM},
                            {"role": "user", "content": packed.pop("message")}]}
    request = {"model": payload["model"], "options": payload["options"],
               "body_sha256": packing.structure.fingerprint(payload),
               "input_tokens": None, "output_tokens": None, "load_ms": None, "called": False,
               "evidence_ids": [item["evidence_id"] for item in packed["evidence"]]}
    answer, reason = REFUSAL, "no_evidence"
    model_start = perf_counter()
    if packed["budget"]["prompt_estimate_with_template"] + budget.output > budget.context:
        reason = "question_exceeds_budget"
    elif packed["evidence"]:
        request["called"] = True
        try:
            response = knowledge._ollama("/api/chat", payload, timeout=timeout)
            request["input_tokens"] = response.get("prompt_eval_count")
            request["output_tokens"] = response.get("eval_count")
            if isinstance(response.get("load_duration"), int):
                request["load_ms"] = round(response["load_duration"] / 1_000_000, 2)
            if (request["input_tokens"] is not None and request["input_tokens"] + budget.output > budget.context):
                reason = "actual_context_budget_exceeded"
            elif response.get("done") is not True or response.get("done_reason") == "length":
                reason = "incomplete_model_output"
            else:
                content = response.get("message", {}).get("content", "").strip()
                answer = knowledge.validate_answer(content, packed["evidence"])
                reason = None if answer["answerable"] else "insufficient_or_invalid_citation"
        except (OSError, URLError, ValueError, TypeError, AttributeError):
            reason = "model_unavailable_or_invalid_response"
    request["elapsed_ms"] = round((perf_counter() - model_start) * 1000, 2) if request["called"] else 0
    return {**answer, "mode": mode, "reason": reason, "pack": packed, "generation": request,
            "elapsed_ms": round((perf_counter() - started) * 1000, 2)}
