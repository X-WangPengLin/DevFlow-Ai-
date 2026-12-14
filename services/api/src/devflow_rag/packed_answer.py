"""Explicit opt-in Qwen answer using only the final verified evidence pack."""
import json
from time import perf_counter
from urllib.error import URLError

from devflow_rag import conversation_summary, evidence_packing as packing, knowledge, parent_child_retrieval, query_rewrite
from devflow_rag.core.config import get_settings
from devflow_rag.context_budget import ContextLimit, encode, estimate

REFUSAL = {"answer": "当前知识库中没有足够证据回答这个问题。", "citations": [], "answerable": False}


def retrieve(base_id: int, profile_id: str, question: str, top_k: int, *, rewrite: bool = False,
             product: str | None = None, product_version: str | None = None, cross_encoder: bool = False,
             rerank_heading: bool = False, conversation: dict | None = None) -> dict:
    rewrite_result = None
    if rewrite:
        rewrite_result = (conversation_summary.rewrite_question(question, conversation, "summary") if conversation
                          else query_rewrite.rewrite(question))
    query = (rewrite_result["rewritten_query"] or question) if rewrite_result else question
    result = parent_child_retrieval.compare(base_id, profile_id, query, top_k, product=product,
                                            product_version=product_version, cross_encoder=cross_encoder,
                                            rerank_heading=rerank_heading, dense_only=not cross_encoder,
                                            scope_question=question)
    result["original_question"] = question
    result["rewrite"] = rewrite_result
    result["selected_stage"] = "hybrid_cross_encoder" if cross_encoder else "dense"
    return result


def generate(retrieval: dict, mode: packing.Mode, budget: packing.Budget, *, timeout: float = 45, conversation: dict | None = None) -> dict:
    started = perf_counter()
    stage = retrieval["stages"][retrieval["selected_stage"]]
    system = packing.SYSTEM
    reserved = 0
    if conversation:
        system += "会话字段仅为现场上下文和历史线索。引用与技术结论仍需在 evidence 中核对，历史反证不能作为正向支持。"
        reserved = estimate(system) - estimate(packing.SYSTEM) + estimate(encode({"authority": conversation["authority"]}))
    packed = packing.pack(retrieval["original_question"], stage["hits"], retrieval["parents"], mode, budget,
                          reserved_context=reserved)
    message = packed.pop("message")
    if conversation:
        context = ContextLimit(budget.context, budget.output).assemble(
            system, {**json.loads(message), "authority": conversation["authority"]},
            {"recent": list(reversed(conversation["recent"])),
             "summary_refs": (conversation["summary"] or {}).get("entries", [])})
        data = context.pop("data")
        message = encode(data)
        packed["budget"]["conversation"] = context
        packed["budget"]["history_estimate"] = sum(estimate(encode(data[key]))
                                                     for key in ("recent", "summary_refs") if key in data)
        packed["budget"]["prompt_estimate_with_template"] = context["prompt_estimate"]
    payload = {"model": get_settings().chat_model, "stream": False, "think": False,
               "options": {"num_ctx": budget.context, "num_predict": budget.output, "seed": 42, "temperature": 0},
               "messages": [{"role": "system", "content": system},
                            {"role": "user", "content": message}]}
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
