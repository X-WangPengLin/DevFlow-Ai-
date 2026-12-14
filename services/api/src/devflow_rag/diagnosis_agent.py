"""Bounded, read-only LangGraph orchestration for the existing diagnosis engine."""

from contextvars import ContextVar
from datetime import datetime, timezone
from time import monotonic, perf_counter, time
from typing import Annotated, TypedDict
from uuid import UUID, uuid4

from fastapi import HTTPException
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from pypdf.errors import PdfReadError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from devflow_rag import diagnosis, diagnosis_cases, incident_memory, knowledge, observations
from devflow_rag.agent_reliability import ToolFailure
from devflow_rag.core.config import get_settings


from devflow_rag import advanced_rag, evidence_packing


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LogInput(ToolInput):
    text: Annotated[str, StringConstraints(min_length=2, max_length=4000)]


class SearchInput(ToolInput):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=300)]
    product: str | None = Field(default=None, max_length=120)
    limit: int = Field(default=10, ge=1, le=10)


class EvidenceInput(ToolInput):
    document_id: UUID
    page: int | None = Field(ge=1)
    sha256: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    source_start: int = Field(ge=0)
    source_end: int = Field(gt=0)
    excerpt: str = Field(min_length=1, max_length=8192)


class SearchHit(EvidenceInput):
    model_config = ConfigDict(extra="ignore")
    chunk_id: int | str
    filename: str
    source_url: str | None
    product: str | None
    product_version: str | None
    heading: str | None
    score: float = Field(allow_inf_nan=False)


class SearchResponse(BaseModel):
    hits: list[SearchHit]
    retrieval: dict | None = None


class EvidenceResponse(BaseModel):
    document_id: UUID
    page: int | None
    sha256: str
    source_start: int
    source_end: int
    excerpt: str


class ObservationResponse(BaseModel):
    observations: list[dict]


class Budget(TypedDict):
    max_steps: int
    max_retrievals: int
    max_tools: int
    timeout_seconds: float
    max_chat_calls: int


class State(TypedDict, total=False):
    run_id: str
    case_id: str | None
    knowledge_base_id: int
    turn_id: int
    user_input: str
    followup_check: dict
    incident_scope: dict
    history: list[dict]
    deadline: float
    expires_at: float
    budget: Budget
    advanced_profile_id: str
    steps: int
    tools: int
    retrievals: int
    chat_calls: int
    trace: list[dict]
    errors: list[dict]
    observations: list[dict]
    reduced: tuple[list[dict], list[dict], list[dict]]
    active_signals: list[dict]
    retrieval_queries: list[str]
    retrieval_results: list[dict]
    verified: dict[str, list[dict]]
    query: dict
    rule: str
    termination_reason: str
    route_reason: str
    diagnosis_report: dict


REFINEMENTS = {
    "CrashLoopBackOff": "Kubernetes debug running pod restart back-off container crashes logs --previous",
    "镜像拉取失败": "Kubernetes ErrImagePull ImagePullBackOff failed to pull image private registry",
    "FailedScheduling": "Kubernetes debug pods Pending scheduler events fitting nodes insufficient resources",
    "HTTP 502": "HTTP 502 Bad Gateway proxy upstream error response status invalid response",
}


RETRIEVAL_TOOLS = ("search_knowledge", "lookup_incidents")


execution = ContextVar("agent_execution", default=None)


def invoke_tool(name: str, payload: dict, state: State) -> BaseModel:
    """Validate the allowlisted action before I/O. Knowledge scope comes from the run."""
    if name == "analyze_logs":
        request = LogInput.model_validate(payload)
        return ObservationResponse(observations=diagnosis.extract_observations(
            request.text, state["history"], state["turn_id"], datetime.now(timezone.utc), state["case_id"],
            **({"check": state["followup_check"]} if state.get("followup_check") else {})
        ))
    if name == "search_knowledge":
        request = SearchInput.model_validate(payload)
        if profile := state.get("advanced_profile_id"):
            deadline = state.get("operation_deadline") or monotonic() + seconds_left(state)
            retrieved = advanced_rag.retrieve(state["knowledge_base_id"], profile, request.query,
                                             deadline=deadline, product=request.product, limit=request.limit)
            stage = retrieved["stages"][retrieved["selected_stage"]]
            dense = retrieved["dense_scores"]
            packed = evidence_packing.pack(request.query, stage["hits"], retrieved["parents"], "packed",
                                           evidence_packing.Budget(evidence=2900))
            originals = {hit["chunk_id"]: hit for hit in stage["hits"]}
            hits = [SearchHit.model_validate({**originals[item["child_ids"][0]], **item,
                    "heading": " > ".join(originals[item["child_ids"][0]]["section_path"]) or None,
                    "score": max(dense.get(child_id, -1.0) for child_id in item["child_ids"])})
                    for item in packed["evidence"]]
            return SearchResponse(hits=hits, retrieval={"mode": "advanced", "stages": list(retrieved["stages"]),
                                  "effective_mode": stage["effective_mode"], "rerank_executed": stage.get("model", {}).get("executed", False),
                                  "packed_estimate": packed["budget"]["evidence_estimate"],
                                  "embedding_calls": retrieved["embedding_calls"]})
        hits = knowledge.search(state["knowledge_base_id"], request.query, request.limit,
                                product=request.product, deadline=state.get("operation_deadline", monotonic() + seconds_left(state)))
        # Older indexed chunks can lack source offsets. They cannot be verified.
        return SearchResponse(hits=[SearchHit.model_validate(hit) for hit in hits
                                    if hit["source_start"] is not None and hit["source_end"] is not None])
    if name == "lookup_incidents" and state.get("incident_scope"):
        request = incident_memory.LookupInput.model_validate(payload)
        if any(getattr(request, key) != value for key, value in state["incident_scope"].items()):
            raise ToolFailure("out_of_scope_query")
        deadline = state.get("operation_deadline", monotonic() + seconds_left(state))
        return incident_memory.LookupResult(incidents=incident_memory.lookup(state["knowledge_base_id"], request, deadline))
    if name == "get_document_evidence":
        request = EvidenceInput.model_validate(payload)
        if request.source_end - request.source_start != len(request.excerpt):
            raise ToolFailure("invalid_range")
        options = {"deadline": state["operation_deadline"]} if "operation_deadline" in state else {}
        source = knowledge.source_text(str(request.document_id), request.page, base_id=state["knowledge_base_id"], **options)
        excerpt = source["text"][request.source_start:request.source_end]
        if source["sha256"] != request.sha256 or source["page"] != request.page or excerpt != request.excerpt:
            raise ToolFailure("source_mismatch")
        return EvidenceResponse(**request.model_dump())
    raise ToolFailure("unknown_tool")


def seconds_left(state: State) -> float:
    if "expires_at" in state:
        return max(0, state["expires_at"] - time())
    return max(0, state["deadline"] - monotonic())


def remaining(state: State) -> dict:
    return {"steps": state["budget"]["max_steps"] - state["steps"],
            "tools": state["budget"]["max_tools"] - state["tools"],
            "retrievals": state["budget"]["max_retrievals"] - state["retrievals"],
            "seconds": round(seconds_left(state), 3),
            "chat_calls": state["budget"]["max_chat_calls"] - state["chat_calls"]}


def time_exhausted(state: State) -> bool:
    return seconds_left(state) <= 0


def event(state: State, name: str, kind: str, start: datetime, clock: float, **details) -> None:
    if owner := execution.get():
        details["attempt_id"] = owner.attempt_id
    state["trace"].append({"run_id": state["run_id"], "kind": kind, "node_name": name,
                           "execution_order": len(state["trace"]) + 1, "start_time": start.isoformat(),
                           "end_time": datetime.now(timezone.utc).isoformat(),
                           "elapsed_ms": round((perf_counter() - clock) * 1000, 2),
                           "remaining_budget": remaining(state), **details})


def tool(state: State, node: str, name: str, payload: dict) -> BaseModel | None:
    if owner := execution.get():
        return owner.call_tool(state, node, name, payload)
    if time_exhausted(state):
        state["termination_reason"] = "time_budget"
        return None
    if state["tools"] >= state["budget"]["max_tools"]:
        state["termination_reason"] = "tool_budget"
        return None
    if name in RETRIEVAL_TOOLS:
        if state["retrievals"] >= state["budget"]["max_retrievals"]:
            state["termination_reason"] = "retrieval_budget"
            return None
        state["retrievals"] += 1
    state["tools"] += 1
    start, clock = datetime.now(timezone.utc), perf_counter()
    result, error = perform_tool(name, payload, state)
    summary = tool_summary(result)
    if time_exhausted(state):
        state["termination_reason"] = "time_budget"
    if error:
        state["errors"].append({"tool": name, "type": error})
    event(state, node, "tool", start, clock, tool_name=name, status="error" if error else "ok",
          error_type=error, tool_result_summary=summary, termination_reason=state.get("termination_reason"))
    return result


def perform_tool(name: str, payload: dict, state: State) -> tuple[BaseModel | None, str | None]:
    try:
        return invoke_tool(name, payload, state), None
    except ToolFailure as exc:
        return None, str(exc)
    except (HTTPException, ValidationError, OSError, PdfReadError, SQLAlchemyError, ValueError, KeyError) as exc:
        return None, type(exc).__name__


def tool_summary(result: BaseModel | None) -> dict:
    if isinstance(result, SearchResponse):
        return {"hits": len(result.hits), **({"retrieval": result.retrieval} if result.retrieval else {})}
    if isinstance(result, ObservationResponse):
        return {"observations": len(result.observations)}
    return {"verified": True} if result is not None else {}


def traced(function):
    def node(state: State, runtime: Runtime) -> State:
        state = {**state, "trace": list(state["trace"]), "errors": list(state["errors"])}
        owner = runtime.context
        token = execution.set(owner)
        if owner:
            state["user_input"] = owner.input_text
        try:
            return run_node(state)
        finally:
            execution.reset(token)

    def run_node(state: State) -> State:
        state["steps"] += 1
        state["route_reason"] = ""
        start, clock = datetime.now(timezone.utc), perf_counter()
        event_index = len(state["trace"])
        event(state, function.__name__, "node", start, clock, status="running")
        function(state)
        state["trace"][event_index].update(
            status="ok", end_time=datetime.now(timezone.utc).isoformat(),
            elapsed_ms=round((perf_counter() - clock) * 1000, 2),
            remaining_budget=remaining(state), route_reason=state["route_reason"],
            termination_reason=state.get("termination_reason")
        )
        if execution.get():
            state.pop("user_input", None)
        return state
    return node


def extract_observations(state: State) -> None:
    result = tool(state, "extract_observations", "analyze_logs", {"text": state["user_input"]})
    state["observations"] = result.observations if isinstance(result, ObservationResponse) else []
    if result is None:
        state.setdefault("termination_reason", "observation_unavailable")


def reduce_observations(state: State) -> None:
    state["reduced"] = observations.reduce([*state["history"], *state["observations"]], state["turn_id"])
    state["active_signals"] = diagnosis.active_signals(state["reduced"][0], state["case_id"])
    state["route_reason"] = "active_signals" if state["active_signals"] else "no_active_signals"


class RefinementChoice(ToolInput):
    query: Annotated[str, StringConstraints(min_length=2, max_length=300)]


def validate_refinement(response: dict, allowed: list[str]) -> str:
    calls = response["message"].get("tool_calls", [])
    if not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict):
        raise ToolFailure("invalid_tool_calls")
    call = calls[0].get("function")
    if not isinstance(call, dict) or call.get("name") != "search_knowledge":
        raise ToolFailure("unknown_tool")
    query = RefinementChoice.model_validate(call.get("arguments")).query
    if query not in allowed:
        raise ToolFailure("out_of_scope_query")
    return query


def choose_refinement(state: State, allowed: list[str]) -> str:
    """Optionally ask Qwen to select a pre-approved query using structured tool calls."""
    if owner := execution.get():
        return owner.choose_refinement(state, allowed)
    if remaining(state)["chat_calls"] <= 0 or time_exhausted(state):
        return allowed[0]
    state["chat_calls"] += 1
    start, clock = datetime.now(timezone.utc), perf_counter()
    selected, error = request_refinement(state, allowed)
    if error:
        state["errors"].append({"tool": "choose_refinement", "type": error})
    event(state, "plan_retrieval", "model", start, clock, tool_name="choose_refinement",
          status="error" if error else "ok", error_type=error, tool_result_summary={"accepted": not error})
    return selected


def request_refinement(state: State, allowed: list[str]) -> tuple[str, str | None]:
    selected, error = allowed[0], None
    try:
        response = refinement_request(allowed, timeout=max(.001, min(5, seconds_left(state))))
        selected = validate_refinement(response, allowed)
    except ToolFailure as exc:
        error = str(exc)
    except (ValidationError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        error = type(exc).__name__
    return selected, error


def refinement_request(allowed: list[str], *, timeout: float, context: int | None = None,
                       output: int = 128) -> dict:
    options = {"temperature": 0, "num_predict": output}
    if context is not None:
        options["num_ctx"] = context
    return knowledge._ollama("/api/chat", {
        "model": get_settings().chat_model, "stream": False, "think": False, "options": options,
        "messages": [{"role": "user", "content": "Select one approved diagnostic follow-up search query."}],
        "tools": [{"type": "function", "function": {"name": "search_knowledge",
                   "description": "Select a diagnostic query from the approved list.",
                   "parameters": {"type": "object", "properties": {"query": {"type": "string", "enum": allowed}},
                                  "required": ["query"]}}}],
    }, timeout=timeout)


def plan_retrieval(state: State) -> None:
    pending = {signal["symptom"] for signal in state["active_signals"]} - state["verified"].keys()
    rules = [rule for rule in diagnosis.RULES if rule.symptom in pending]
    if not rules:
        state["termination_reason"] = "evidence_sufficient" if state["verified"] else "missing_information"
        return
    for refinement in (False, True):
        available = {REFINEMENTS[rule.symptom] if refinement else rule.query: rule for rule in rules}
        available = {query: rule for query, rule in available.items()
                     if " ".join(query.casefold().split()) not in state["retrieval_queries"]}
        if not available:
            continue
        if remaining(state)["retrievals"] <= 0:
            state["termination_reason"] = "retrieval_budget"
            return
        if remaining(state)["tools"] <= 0:
            state["termination_reason"] = "tool_budget"
            return
        if remaining(state)["steps"] <= 1:
            state["termination_reason"] = "step_budget"
            return
        query = choose_refinement(state, list(available)) if refinement else next(iter(available))
        state["rule"] = available[query].symptom
        state["query"] = SearchInput(query=query, product=available[query].product).model_dump()
        state["route_reason"] = "refine_missing_evidence" if refinement else "initial_dense"
        return
    retrieval_errors = any(item["tool"] != "choose_refinement" for item in state["errors"])
    state["termination_reason"] = ("retrieval_unavailable" if retrieval_errors and not state["verified"]
                                   else "missing_information")


def retrieve_knowledge(state: State) -> None:
    query = SearchInput.model_validate(state["query"])
    state["retrieval_queries"] = [*state["retrieval_queries"], " ".join(query.query.casefold().split())]
    result = tool(state, "retrieve_knowledge", "search_knowledge", query.model_dump())
    state["retrieval_results"] = result.model_dump(mode="json")["hits"] if isinstance(result, SearchResponse) else []
    state["route_reason"] = "check_retrieved_evidence" if state["retrieval_results"] else "no_retrieved_evidence"


def verify_evidence(state: State) -> None:
    rule = next(rule for rule in diagnosis.RULES if rule.symptom == state["rule"])
    for hit in diagnosis.supporting_hits(rule, state["retrieval_results"]):
        result = tool(state, "verify_evidence", "get_document_evidence",
                      {field: hit[field] for field in EvidenceInput.model_fields})
        if result is not None:
            state["verified"] = {**state["verified"], rule.symptom: [hit]}
            state["route_reason"] = "verified_source"
            return
        if state.get("termination_reason"):
            return
    state["route_reason"] = "no_verified_source"


def attach_incident_experience(state: State, report: dict) -> None:
    scope = state.get("incident_scope")
    signals = sorted({item["symptom"] for item in report["observed_signals"]})
    budget = remaining(state)
    if not scope or not signals or budget["tools"] <= 0 or budget["retrievals"] <= 0 or time_exhausted(state):
        return
    if scope["product"] != "Kubernetes" and any(signal != "HTTP 502" for signal in signals):
        return
    if state.get("termination_reason") not in {"evidence_sufficient", "missing_information", "case_evidence_requires_review"}:
        return
    # Use verified diagnostic labels as the current description. Do not send raw logs or free-form scope to the embedder.
    observations_summary = sorted({item["candidate_id"].replace("_", " ") for item in report["candidate_assessments"]
                                   if item.get("candidate_id") and item["status"] == "case_supported"})
    query = " ".join([scope["product"], *signals, *observations_summary])[:500]
    result = tool(state, "build_report", "lookup_incidents",
                  {**scope, "query": query, "signals": signals, "top_k": 3})
    if not isinstance(result, incident_memory.LookupResult):
        return
    blocked = {item["symptom"] for item in report["candidate_assessments"]
               if item["status"] in {"contradicted", "conflicted"}}
    blocked.update(item["predicate"] for item in report["observation_states"] if item["status"] == "CONFLICTED")
    report["incident_experience"] = [
        {**item, "current_conflict": bool(blocked.intersection(item["similar_signals"]))} for item in result.incidents
    ]


def build_report(state: State) -> None:
    if not state.get("termination_reason"):
        state["termination_reason"] = "time_budget" if time_exhausted(state) else "step_budget"
    reduced = state.get("reduced")
    if reduced is None:
        reduced = observations.reduce([*state["history"], *state["observations"]], state["turn_id"])
    signals = diagnosis.active_signals(reduced[0], state["case_id"])
    report = diagnosis.report_for_signals(state["knowledge_base_id"], signals, retrieved=state["verified"])
    state["diagnosis_report"] = diagnosis.assess_observations(report, state["observations"], state["history"], *reduced)
    if state["termination_reason"] == "evidence_sufficient" and state["diagnosis_report"]["status"] == "insufficient_evidence":
        state["termination_reason"] = "case_evidence_requires_review"
    attach_incident_experience(state, state["diagnosis_report"])
    state["route_reason"] = "return_verified_evidence_and_follow_up"


def route(state: State) -> str:
    if state.get("termination_reason"):
        return "build_report"
    if time_exhausted(state) or state["steps"] >= state["budget"]["max_steps"] - 1:
        return "stop"
    return "continue"


def continuation(next_node: str, *, require_hits: bool = False):
    def choose(state: State) -> str:
        if route(state) != "continue":
            return "build_report"
        if require_hits and not state["retrieval_results"]:
            return "plan_retrieval"
        return next_node
    return choose


def compile_graph(checkpointer=None, *, checkpoint_each_node: bool = False):
    graph = StateGraph(State)
    nodes = (extract_observations, reduce_observations, plan_retrieval, retrieve_knowledge, verify_evidence, build_report)
    for node in nodes:
        graph.add_node(node.__name__, traced(node))
    graph.add_conditional_edges(START, continuation("extract_observations"), ["extract_observations", "build_report"])
    for node, next_node in ((extract_observations, reduce_observations), (reduce_observations, plan_retrieval),
                            (plan_retrieval, retrieve_knowledge), (verify_evidence, plan_retrieval)):
        graph.add_conditional_edges(node.__name__, continuation(next_node.__name__), [next_node.__name__, "build_report"])
    graph.add_conditional_edges("retrieve_knowledge", continuation("verify_evidence", require_hits=True),
                                ["verify_evidence", "plan_retrieval", "build_report"])
    graph.add_edge("build_report", END)
    return graph.compile(checkpointer=checkpointer, interrupt_after="*" if checkpoint_each_node else None)


graph = compile_graph()


def describe_graph() -> str:
    return graph.get_graph().draw_mermaid()


def execution_budget() -> Budget:
    settings = get_settings()
    return {"max_steps": settings.agent_max_steps, "max_retrievals": settings.agent_max_retrievals,
                      "max_tools": settings.agent_max_tools, "timeout_seconds": settings.agent_timeout_seconds,
                      "max_chat_calls": settings.agent_max_chat_calls}


def case_context(base_id: int, case_id: UUID | None) -> tuple[int, list[dict]]:
    case_key = str(case_id) if case_id else None
    history = []
    turn_id = 1
    with knowledge.SessionLocal() as session:
        if session.get(knowledge.KnowledgeBase, base_id) is None:
            raise HTTPException(404, "知识库不存在")
        if case_key:
            case = session.get(diagnosis_cases.DiagnosisCase, case_key)
            if case is None or case.base_id != base_id:
                raise HTTPException(404, "当前知识库没有该诊断案例")
            runs = session.scalars(select(diagnosis_cases.DiagnosisRun)
                                   .where(diagnosis_cases.DiagnosisRun.case_id == case_key)
                                   .order_by(diagnosis_cases.DiagnosisRun.revision)).all()
            if runs:
                history = diagnosis_cases.observation_history(runs)
                turn_id = runs[-1].revision + 1
    return turn_id, history


def initial_state(run_id: str, base_id: int, case_key: str | None, turn_id: int, history: list[dict],
                  budget: Budget) -> State:
    return {"run_id": run_id, "case_id": case_key, "knowledge_base_id": base_id, "turn_id": turn_id,
            "history": history, "budget": budget, "steps": 0, "tools": 0, "retrievals": 0, "chat_calls": 0,
            "trace": [], "errors": [], "observations": [], "retrieval_queries": [], "verified": {}}


def run(base_id: int, text: str, case_id: UUID | None = None) -> dict:
    budget = execution_budget()
    deadline = monotonic() + budget["timeout_seconds"]
    turn_id, history = case_context(base_id, case_id)
    state = initial_state(str(uuid4()), base_id, str(case_id) if case_id else None, turn_id, history, budget)
    result = graph.invoke({**state, "user_input": text, "deadline": deadline},
                          {"recursion_limit": budget["max_steps"] + 2})
    model_choice_used = any(item["kind"] == "model" and item["status"] == "ok" for item in result["trace"])
    return {key: result[key] for key in (
        "run_id", "case_id", "knowledge_base_id", "turn_id", "diagnosis_report", "trace",
        "termination_reason", "budget", "steps", "tools", "retrievals", "errors"
    )} | {"remaining_budget": remaining(result), "dispatch": "model_assisted" if model_choice_used else "deterministic",
          "chat_calls": result["chat_calls"]}
