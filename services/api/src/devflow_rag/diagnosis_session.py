"""Persist the human wait in LangGraph while the Harness owns each active phase."""

import hashlib
import json
from datetime import timedelta
from typing import TypedDict
from uuid import UUID, uuid4

from fastapi import HTTPException
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from psycopg.types.json import Jsonb

from devflow_rag import agent_harness as harness, diagnosis_agent, diagnosis_checks, incident_memory, conversation_summary, parent_child_index
from devflow_rag.core.config import get_settings


class State(TypedDict, total=False):
    phase: int
    check: dict | None
    reason: str | None


def load_session(conn, base_id: int, session_id: UUID) -> dict:
    if conn.execute("SELECT to_regclass('diagnosis_sessions') IS NOT NULL AS ready").fetchone()["ready"] is False:
        raise HTTPException(503, "交互式诊断需要 0007 迁移")
    row = conn.execute("SELECT * FROM diagnosis_sessions WHERE id=%s AND base_id=%s",
                       (session_id, base_id)).fetchone()
    if row is None:
        raise HTTPException(404, "当前知识库没有该诊断会话")
    return row


def turns(conn, session_id: UUID) -> list[dict]:
    return conn.execute("""
        SELECT phase, check_id, request_id, fingerprint, input_kind, input_text, target, status,
               accepted_at, run_id, decision FROM human_turns WHERE session_id=%s ORDER BY phase
    """, (session_id,)).fetchall()


def signature(kind: str, text: str | None) -> str:
    return hashlib.sha256(json.dumps([kind, text], ensure_ascii=False).encode()).hexdigest()


def phase_report(conn, session: dict, received: list[dict], item: dict) -> dict | None:
    if item["input_kind"] in {"skip", "unavailable"}:
        return next((turn["decision"]["report"] for turn in reversed(received)
                     if turn["phase"] < item["phase"] and turn["decision"] and turn["run_id"]), None)

    if item["run_id"] is None:
        history = [*session["seed"]]
        for previous in received:
            if previous["phase"] < item["phase"] and previous["run_id"] and previous["decision"]:
                history.extend(previous["decision"]["report"]["observations"])
        turn_id = session["first_turn"] + item["phase"] - 1
        with conn.transaction():
            run = harness.insert_run(conn, session["base_id"], session["case_id"], turn_id, item["input_text"],
                                     {"history": history, "check": item["target"]}, session["policy"],
                                     session_expiry=session["expires_at"])
            conn.execute("""
                UPDATE human_turns SET run_id=%s, input_text=NULL WHERE session_id=%s AND phase=%s
            """, (run["id"], session["id"], item["phase"]))
        item["run_id"] = run["id"]

    execution = harness.get(session["base_id"], item["run_id"])
    if execution["status"] not in harness.TERMINAL:
        execution = harness.advance(session["base_id"], item["run_id"], execution["version"])
    if execution["status"] in {"FAILED", "CANCELLED"}:
        return None
    if execution["status"] != "COMPLETED":
        raise HTTPException(409, "当前阶段尚未完成，请重试恢复")
    return execution["diagnosis_report"]


def build_graph(conn, session: dict):
    def evaluate(state: State) -> State:
        phase = state["phase"]
        received = turns(conn, session["id"])
        current = received[phase - 1]
        if current["decision"] is not None:
            return current["decision"]["graph"]
        if harness.now() >= session["expires_at"]:
            return {"check": None, "reason": "session_expired"}
        report = phase_report(conn, session, received, current)
        handled = {str(item["check_id"]) for item in received if item["check_id"] and item["phase"] <= phase}
        reason = None
        check = None
        if report is None:
            reason = "phase_failed"
        elif phase >= session["max_phases"]:
            reason = "phase_budget_exhausted"
        elif harness.now() >= session["expires_at"]:
            reason = "session_expired"
        else:
            check = diagnosis_checks.plan(session["id"], report, handled)
            if check:
                has_specific_observation = any(
                    candidate["symptom"] == check["symptom"] and candidate["status"] == "case_supported"
                    and candidate.get("case_evidence") for candidate in report["candidate_assessments"]
                )
                active_status = incident_memory.current_statuses(conn, session["base_id"], [report])
                history = next((item for item in report.get("incident_experience", [])
                                if check["symptom"] in item["similar_signals"] and not item["current_conflict"]
                                and not has_specific_observation and not item["mismatch_conditions"] and active_status.get(
                                    f"{item['incident_id']}:{item['version']}") == "CONFIRMED"), None)
                if history:
                    check["historical_reference"] = {"incident_id": history["incident_id"], "version": history["version"]}
            if check is None:
                reason = ("current_report_ready" if report["hypotheses"] else "no_further_information")
        result = {"check": check, "reason": reason}
        accepted_kind = current["input_kind"]
        outcome = {"skip": "SKIPPED", "unavailable": "UNAVAILABLE"}.get(accepted_kind, "RECORDED")
        if report is None:
            outcome = "FAILED"
        elif current["target"] and accepted_kind not in {"skip", "unavailable"}:
            observations = report.get("observations", [])
            if not any(item["polarity"] != "UNCERTAIN" for item in observations):
                outcome = "UNRESOLVED"
        conn.execute("""
            UPDATE human_turns SET decision=%s, status=%s
            WHERE session_id=%s AND phase=%s AND decision IS NULL
        """, (Jsonb({"graph": result, "report": report}), outcome, session["id"], phase))
        return result

    def await_human(state: State) -> State:
        response = interrupt(state["check"])
        if response != state["phase"] + 1:
            raise ValueError("Human phase mismatch")
        return {"phase": response}

    workflow = StateGraph(State)
    workflow.add_node("evaluate", evaluate)
    workflow.add_node("await_human", await_human)
    workflow.add_edge(START, "evaluate")
    workflow.add_conditional_edges("evaluate", lambda state: "await_human" if state.get("check") else END,
                                   ["await_human", END])
    workflow.add_edge("await_human", "evaluate")
    return workflow.compile(checkpointer=harness.saver(conn))


def graph_config(session: dict) -> dict:
    return {"configurable": {"thread_id": str(session["thread_id"])}}


def present(session: dict, received: list[dict], snapshot) -> dict:
    opened: list = [value for task in snapshot.tasks for value in task.interrupts]
    values = snapshot.values
    has_pending = bool(received and received[-1]["phase"] > values.get("phase", 0))
    expired = harness.now() >= session["expires_at"]
    reason = session["closed_reason"] or values.get("reason")
    if session["status"] in {"CANCELLED", "COMPLETED"}:
        status = session["status"]
    elif reason and not snapshot.next:
        status = "FAILED" if reason == "phase_failed" else "EXPIRED" if reason == "session_expired" else "COMPLETED"
    elif expired:
        status, reason = "EXPIRED", "session_expired"
    else:
        status = "WAITING" if opened and not has_pending else "ACTIVE"
    check = opened[0].value if status == "WAITING" else None
    reports = [{"phase": item["phase"], "turn_id": session["first_turn"] + item["phase"] - 1,
                "run_id": str(item["run_id"]), "report": item["decision"]["report"],
                "check": item["decision"]["graph"]["check"]}
               for item in received if item["run_id"] and item["decision"] and item["decision"]["report"]]
    max_phases, policy = session["max_phases"], session["policy"]
    reserved = sum(item["run_id"] is not None for item in received)
    totals = {name: policy[name] * max_phases for name in
              ("max_steps", "max_tools", "max_retrievals", "max_chat_calls", "timeout_seconds")}
    for key in ("input_budget", "output_budget"):
        totals[key] = policy["policy"][key] * max_phases if policy["max_chat_calls"] else 0
    cap_remaining = {key: value * (max_phases - reserved) / max_phases for key, value in totals.items()}
    return {"diagnosis_session_id": str(session["id"]), "thread_id": str(session["thread_id"]),
            "knowledge_base_id": session["base_id"], "case_id": session["case_id"],
            "status": status, "reason": reason, "expires_at": session["expires_at"].isoformat(),
            "phase": received[-1]["phase"], "max_phases": max_phases, "expired": expired, "check": check,
            "wait_id": opened[0].id if status == "WAITING" else None,
            "checkpoint_id": snapshot.config["configurable"].get("checkpoint_id"),
            "budget": {"per_phase": policy, "session_limit": totals, "phases_reserved": reserved,
                       "remaining": cap_remaining},
            "reports": reports,
            "decisions": [{"phase": item["phase"], "check_id": str(item["check_id"]) if item["check_id"] else None,
                           "kind": item["input_kind"], "status": item["status"], "accepted_at": item["accepted_at"]}
                          for item in received]}


def current(conn, session: dict) -> dict:
    graph = build_graph(conn, session)
    view = present(session, turns(conn, session["id"]), graph.get_state(graph_config(session)))
    view["incident_statuses"] = incident_memory.current_statuses(
        conn, session["base_id"], [item["report"] for item in view["reports"]]
    )
    if session["policy"].get("advanced_profile_id"):
        view["advanced_profile_id"] = session["policy"]["advanced_profile_id"]
    view["incident_scope"] = session["policy"].get("incident_scope")
    if session["policy"].get("conversation_enabled"):
        view["conversation_enabled"] = True
    return view


def drive(conn, session: dict) -> dict:
    received = turns(conn, session["id"])
    graph = build_graph(conn, session)
    config = graph_config(session)
    snapshot = graph.get_state(config)
    view = present(session, received, snapshot)
    if view["status"] != "ACTIVE":
        return current(conn, session)
    latest = received[-1]["phase"]
    if not snapshot.values:
        payload = {"phase": 1}
    elif any(task.interrupts for task in snapshot.tasks):
        payload = Command(resume=latest)
    else:
        payload = None
    graph.invoke(payload, config, durability="sync")
    return current(conn, session)


def create(base_id: int, text: str, case_id: UUID | None, incident_scope: dict | None = None,
           *, retain_conversation: bool = False, advanced_profile_id: str | None = None) -> dict:
    if incident_scope:
        incident_memory.verify_redaction(incident_scope.values())
    if retain_conversation:
        incident_memory.verify_redaction([text])
    settings = get_settings()
    start_turn, history = diagnosis_agent.case_context(base_id, case_id)
    session_id = uuid4()
    policy = {**diagnosis_agent.execution_budget(), "policy": harness.reliability_policy()}
    if incident_scope:
        policy["incident_scope"] = incident_scope
    if retain_conversation:
        policy["conversation_enabled"] = True
    if advanced_profile_id:
        parent_child_index.require_profile(base_id, advanced_profile_id)
        policy["advanced_profile_id"] = advanced_profile_id
    expiry = harness.now() + timedelta(seconds=settings.diagnostic_session_expiry_seconds)
    with harness.connect() as conn:
        if not conn.execute("SELECT to_regclass('diagnosis_sessions') IS NOT NULL AS ready").fetchone()["ready"]:
            raise HTTPException(503, "交互式诊断需要 0007 迁移")
        if retain_conversation:
            conversation_summary.require_storage(conn)
        if not harness.lock(conn, session_id):
            raise HTTPException(409, "诊断会话暂不可创建")
        with conn.transaction():
            session = conn.execute("""
                INSERT INTO diagnosis_sessions (id,thread_id,base_id,case_id,seed,first_turn,policy,max_phases,expires_at,status)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'OPEN') RETURNING *
            """, (session_id, uuid4(), base_id, str(case_id) if case_id else None, Jsonb(history), start_turn,
                  Jsonb(policy), settings.diagnostic_session_max_phases, expiry)).fetchone()
            conn.execute("""
                INSERT INTO human_turns(session_id,phase,fingerprint,input_kind,input_text)
                VALUES (%s,1,%s,'initial',%s)
            """, (session_id, signature("initial", text), text))
            if retain_conversation:
                conversation_summary.record(conn, session_id, 1, text)
        return current(conn, session)


def get(base_id: int, session_id: UUID) -> dict:
    with harness.connect() as conn:
        return current(conn, load_session(conn, base_id, session_id))


def continue_pending(base_id: int, session_id: UUID) -> dict:
    with harness.connect() as conn:
        session = load_session(conn, base_id, session_id)
        if not harness.lock(conn, session_id):
            raise HTTPException(409, "当前阶段已有执行者")
        return drive(conn, load_session(conn, base_id, session_id))


def submit(base_id: int, session_id: UUID, check_id: UUID, request_id: UUID, kind: str, text: str | None) -> dict:
    with harness.connect() as conn:
        session = load_session(conn, base_id, session_id)
        if not harness.lock(conn, session_id):
            raise HTTPException(409, "当前阶段已有执行者，请刷新")
        session = load_session(conn, base_id, session_id)
        view = current(conn, session)
        digest = signature(kind, text)
        previous = next((item for item in turns(conn, session_id) if item["request_id"] == request_id), None)
        if previous:
            if previous["fingerprint"] != digest or previous["check_id"] != check_id:
                raise HTTPException(409, "提交编号已用于其他输入")
            return drive(conn, session)
        check = view["check"]
        if view["status"] != "WAITING" or not check or check["check_id"] != str(check_id):
            raise HTTPException(409, "该核查项已消耗、过期或不属于当前会话")
        if text:
            try:
                diagnosis_checks.validate_subject(text, check["subject"])
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        if text and session["policy"].get("conversation_enabled"):
            incident_memory.verify_redaction([text])
        phase = view["phase"] + 1
        with conn.transaction():
            conn.execute("""
                INSERT INTO human_turns (session_id,phase,check_id,request_id,fingerprint,input_kind,input_text,target)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            """, (session_id, phase, check_id, request_id, digest, kind, text, Jsonb(check)))
            if session["policy"].get("conversation_enabled"):
                conversation_summary.record(conn, session_id, phase, text)
        return drive(conn, session)


def close(base_id: int, session_id: UUID, action: str) -> dict:
    with harness.connect() as conn:
        session = load_session(conn, base_id, session_id)
        if not harness.lock(conn, session_id):
            raise HTTPException(409, "当前阶段还在执行")
        session = load_session(conn, base_id, session_id)
        view = current(conn, session)
        if view["status"] not in {"WAITING", "ACTIVE"}:
            raise HTTPException(409, "会话已经结束")
        # Clean up any accepted input or owned run left pending by an interrupted worker.
        for item in turns(conn, session_id):
            if item["run_id"]:
                run = harness.get(base_id, item["run_id"])
                if run["status"] not in harness.TERMINAL:
                    harness.cancel(base_id, item["run_id"], run["version"])
        with conn.transaction():
            conn.execute("UPDATE human_turns SET input_text=NULL WHERE session_id=%s", (session_id,))
            session = conn.execute("""
                UPDATE diagnosis_sessions SET status=%s, closed_reason=%s, seed='[]'::jsonb
                WHERE id=%s RETURNING *
            """, ("CANCELLED" if action == "cancel" else "COMPLETED",
                  "user_cancelled" if action == "cancel" else "user_finished", session_id)).fetchone()
        return current(conn, session)


def trace(base_id: int, session_id: UUID) -> dict:
    with harness.connect() as conn:
        session = load_session(conn, base_id, session_id)
        view = current(conn, session)
        executions = []
        history = turns(conn, session_id)
        for item in history:
            if item["run_id"]:
                run = harness.get(base_id, item["run_id"])
                run.pop("diagnosis_report", None)
                executions.append(run)
        view.pop("reports")
        graph = build_graph(conn, session)
        checkpoints = [{"checkpoint_id": state.config["configurable"].get("checkpoint_id"),
                        "phase": state.values.get("phase"), "next": list(state.next),
                        "wait_ids": [event.id for task in state.tasks for event in task.interrupts],
                        "created_at": state.created_at}
                       for state in graph.get_state_history(graph_config(session))]
        return {**view, "runs": executions, "checkpoints": list(reversed(checkpoints)),
                "plans": [{"phase": item["phase"], "check": item["decision"]["graph"]["check"]}
                          for item in history if item["decision"]]}
