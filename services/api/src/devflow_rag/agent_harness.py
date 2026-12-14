"""PostgreSQL ownership, LangGraph checkpointing and a bounded tool journal."""

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from time import monotonic, perf_counter, sleep, time
from uuid import UUID, uuid4

import psycopg
from fastapi import HTTPException
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from sqlalchemy.engine import make_url

from devflow_rag import diagnosis_agent as agent
from devflow_rag.agent_reliability import Category, Failure, classify, token_charge
from devflow_rag.core.config import get_settings

logger = logging.getLogger(__name__)
EXECUTION_REVISION = 2
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED"}
RESULT_TYPES = {"analyze_logs": agent.ObservationResponse, "search_knowledge": agent.SearchResponse,
                "get_document_evidence": agent.EvidenceResponse,
                "lookup_incidents": agent.incident_memory.LookupResult}


def fault_hook(point: str, name: str, run_id: str) -> None:
    """Inert in the API; replaced only by the isolated process test launcher."""


def connect():
    url = make_url(get_settings().database_url).set(drivername="postgresql")
    return psycopg.connect(url.render_as_string(hide_password=False), autocommit=True,
                           row_factory=dict_row, connect_timeout=5,
                           options="-c search_path=agent_checkpoint,pg_catalog")


def saver(conn):
    return PostgresSaver(conn, serde=JsonPlusSerializer(allowed_msgpack_modules=[], allowed_json_modules=[]))


def setup() -> None:
    with connect() as conn:
        # Prevent simultaneous initialization by two administrators.
        conn.execute("SELECT pg_advisory_lock(917228036821)")
        saver(conn).setup()


def fingerprint() -> str:
    settings = get_settings()
    encoded = json.dumps([settings.embedding_model, settings.chat_model, settings.min_similarity])
    return hashlib.sha256(encoded.encode()).hexdigest()


def now() -> datetime:
    return datetime.now(timezone.utc)


def lifecycle(status: str, reason: str, *, attempt_id=None, **details) -> Jsonb:
    return Jsonb([{"kind": "lifecycle", "status": status, "reason": reason, "at": now().isoformat(),
                   "attempt_id": str(attempt_id) if attempt_id else None, **details}])


def row_for(conn, base_id: int, run_id: UUID, *, for_update=False):
    query = "SELECT * FROM runs WHERE id=%s AND base_id=%s"
    row = conn.execute(query + (" FOR UPDATE" if for_update else ""), (run_id, base_id)).fetchone()
    if row is None:
        raise HTTPException(404, "当前知识库没有该运行")
    return row


def lock(conn, run_id: UUID) -> bool:
    row = conn.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 29071)) AS acquired",
                       (str(run_id),)).fetchone()
    return row["acquired"]


def usage(conn, run_id: UUID) -> dict:
    row = conn.execute("""
        SELECT coalesce(sum(attempts) FILTER (WHERE tool_name <> 'choose_refinement'),0) AS tools,
               coalesce(sum(attempts) FILTER (WHERE tool_name IN ('search_knowledge','lookup_incidents')),0) AS retrievals,
               coalesce(sum(attempts) FILTER (WHERE tool_name = 'choose_refinement'),0) AS chat_calls,
               count(*) FILTER (WHERE tool_name <> 'choose_refinement') AS logical_tool_calls,
               coalesce(sum(reused),0) AS reused_results
        FROM tool_calls WHERE run_id=%s
    """, (run_id,)).fetchone()
    return {key: int(value) for key, value in row.items()}


def tool_records(conn, run_id: UUID) -> list[dict]:
    rows = conn.execute("""
        SELECT call_id AS logical_tool_call_id, tool_name, status,
               attempts AS attempt_count, reused AS reuse_count, started_at, completed_at,
               last_attempt_id, error_type, error_category,
               CASE WHEN status='COMMITTED' AND result IS NOT NULL THEN call_id END AS result_reference
        FROM tool_calls WHERE run_id=%s ORDER BY started_at, call_id
    """, (run_id,)).fetchall()
    return rows


def attempts_for(conn, run_id) -> list[dict]:
    return conn.execute("""
        SELECT call_id AS logical_tool_call_id, number AS physical_attempt_number, attempt_id,
               started_at, completed_at, metadata
        FROM tool_attempts WHERE run_id=%s ORDER BY started_at, call_id, number
    """, (run_id,)).fetchall()


def model_usage(attempts: list[dict], policy: dict) -> dict:
    tokens = [row["metadata"]["model_token_usage"] for row in attempts if "model_token_usage" in row["metadata"]]
    result = {"unknown_attempts": sum(t["reported_input"] is None or t["reported_output"] is None for t in tokens)}
    for direction in ("input", "output"):
        reported = sum(t[f"reported_{direction}"] or 0 for t in tokens)
        charged = sum(t[f"charged_{direction}"] for t in tokens)
        result.update({f"reported_{direction}": reported, f"charged_{direction}": charged,
                       f"remaining_{direction}": max(0, policy.get(f"{direction}_budget", 0) - charged)})
    return result


def reliability_policy() -> dict:
    settings = get_settings()
    return {"attempt_limit": settings.agent_tool_max_attempts, "timeout": settings.agent_tool_timeout_seconds,
            "backoff": settings.agent_retry_delay_seconds, "context": settings.agent_model_context_tokens,
            "output": settings.agent_model_max_output_tokens, "input_budget": settings.agent_model_input_budget,
            "output_budget": settings.agent_model_output_budget}


def public_run(conn, row) -> dict:
    counts = usage(conn, row["id"])
    attempts = attempts_for(conn, row["id"])
    projection = row["projection"]
    budget_state = dict(budget=row["budget"], expires_at=row["expires_at"].timestamp(),
                        steps=projection.get("steps", 0), **counts)
    remaining_budget = agent.remaining(budget_state)
    if row["status"] in TERMINAL:
        remaining_budget["seconds"] = round(max(0, (row["expires_at"] - row["updated_at"]).total_seconds()), 3)
    return {"run_id": str(row["id"]), "thread_id": str(row["thread_id"]),
            "attempt_id": str(row["attempt_id"]) if row["attempt_id"] else None,
            "knowledge_base_id": row["base_id"], "case_id": row["case_id"], "turn_id": row["turn_id"],
            "status": row["status"], "version": row["version"], "attempts": row["attempts"],
            "recovery_count": max(0, row["attempts"] - 1), "pause_requested": row["pause_requested"],
            "expires_at": row["expires_at"].isoformat(), "checkpoint_id": row["checkpoint_id"], "cancel_requested": row["cancel_requested"],
            "next_node": row["next_node"], "steps": budget_state["steps"], **counts,
            "budget": row["budget"], "remaining_budget": remaining_budget,
            "termination_reason": projection.get("termination_reason"),
            "trace": projection.get("trace", []), "lifecycle": row["events"],
            "diagnosis_report": row["report"], "tool_records": tool_records(conn, row["id"]),
            "physical_attempts": attempts, "model_token_usage": model_usage(attempts, row["budget"].get("policy", {})),
            "retries": sum(item["physical_attempt_number"] > 1 for item in attempts)}


def create(base_id: int, text: str, case_id: UUID | None) -> dict:
    turn, history = agent.case_context(base_id, case_id)
    budget = {**agent.execution_budget(), "policy": reliability_policy()}
    with connect() as conn:
        ready = conn.execute("SELECT to_regclass('checkpoint_migrations') IS NOT NULL AND to_regclass('tool_attempts') IS NOT NULL AS ready").fetchone()
        if not ready["ready"]:
            raise HTTPException(503, "持久化尚未初始化，请完成数据库迁移和 Checkpointer 初始化")
        return public_run(conn, insert_run(conn, base_id, str(case_id) if case_id else None, turn, text, history, budget))


def insert_run(conn, base_id, case_id, turn, text, seed, budget, *, session_expiry=None):
    """Register one run, optionally inside the session's phase-link transaction."""
    expires = now() + timedelta(seconds=budget["timeout_seconds"])
    if session_expiry is not None:
        expires = min(expires, session_expiry)
    return conn.execute("""
        INSERT INTO runs (id, thread_id, base_id, case_id, turn_id, input_text, seed,
                          budget, expires_at, revision, settings_fingerprint, status, events)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'CREATED',%s) RETURNING *
    """, (uuid4(), uuid4(), base_id, case_id, turn, text, Jsonb(seed), Jsonb(budget), expires,
          EXECUTION_REVISION, fingerprint(), lifecycle("CREATED", "run_created"))).fetchone()


def configure(row) -> dict:
    return {"configurable": {"thread_id": str(row["thread_id"])},
            "recursion_limit": row["budget"]["max_steps"] + 4}


def get_snapshot(graph, row):
    snapshot = graph.get_state(configure(row))
    values = snapshot.values
    if values and (values.get("run_id") != str(row["id"]) or values.get("knowledge_base_id") != row["base_id"]
                   or values.get("case_id") != row["case_id"] or values.get("turn_id") != row["turn_id"]
                   or values.get("budget") != row["budget"]
                   or values.get("expires_at") != row["expires_at"].timestamp()
                   or not 0 <= values["steps"] <= row["budget"]["max_steps"]):
        raise ValueError("Checkpoint identity mismatch")
    checkpoint_id = snapshot.config["configurable"].get("checkpoint_id")
    if row["checkpoint_id"] and (not checkpoint_id or checkpoint_id < row["checkpoint_id"] or not values):
        raise ValueError("Checkpoint disappeared or moved backward")
    if values and snapshot.next and len(snapshot.next) != 1:
        raise ValueError("Unexpected graph concurrency")
    return snapshot


def projection_for(snapshot) -> tuple[dict, str | None, str | None]:
    values = snapshot.values
    checkpoint_id = snapshot.config["configurable"].get("checkpoint_id")
    return ({key: values[key] for key in ("steps", "trace", "termination_reason") if key in values},
            checkpoint_id, next(iter(snapshot.next), None))


def store_projection(conn, row, snapshot) -> None:
    projection, checkpoint_id, next_node = projection_for(snapshot)
    conn.execute("""
        UPDATE runs SET projection=%s, checkpoint_id=%s, next_node=%s, updated_at=clock_timestamp()
        WHERE id=%s AND attempt_id=%s AND status='RUNNING'
    """, (Jsonb(projection), checkpoint_id, next_node, row["id"], row["attempt_id"]))


def finish(conn, row, status: str, reason: str, snapshot=None) -> dict:
    projection, checkpoint_id, next_node = projection_for(snapshot) if snapshot else (
        row["projection"], row["checkpoint_id"], row["next_node"])
    with conn.transaction():
        current = row_for(conn, row["base_id"], row["id"], for_update=True)
        if current["status"] != "RUNNING" or current["attempt_id"] != row["attempt_id"]:
            return public_run(conn, current)
        if current["cancel_requested"]:
            status, reason = "CANCELLED", "cancelled"
        report = snapshot.values["diagnosis_report"] if status == "COMPLETED" else None
        if status in {"FAILED", "CANCELLED"}:
            projection = {**projection, "termination_reason": reason}
        done = conn.execute("""
            UPDATE runs SET projection=%s, checkpoint_id=%s, next_node=%s, status=%s, report=%s,
                            input_text=CASE WHEN %s IN ('COMPLETED','FAILED','CANCELLED') THEN NULL ELSE input_text END,
                            seed=CASE WHEN %s IN ('COMPLETED','FAILED','CANCELLED') THEN '[]'::jsonb ELSE seed END,
                            updated_at=clock_timestamp(), pause_requested=false, version=version+1,
                            events=events || %s
            WHERE id=%s AND attempt_id=%s AND status='RUNNING' RETURNING *
        """, (Jsonb(projection), checkpoint_id, next_node, status, Jsonb(report) if report is not None else None,
              status, status, lifecycle(status, reason, attempt_id=row["attempt_id"], checkpoint_id=checkpoint_id,
                                        next_node=next_node, usage=usage(conn, row["id"]),
                                        cancellation_effective=status == "CANCELLED"), row["id"],
              row["attempt_id"])).fetchone()
    return public_run(conn, done)


def mark_recoverable(conn, row):
    # The caller holds the same advisory lock used by graph execution.
    graph = agent.compile_graph(saver(conn), checkpoint_each_node=True)
    try:
        snapshot = get_snapshot(graph, row)
        if snapshot.values:
            store_projection(conn, row, snapshot)
    except (ValueError, TypeError, KeyError, psycopg.DataError) as exc:
        logger.warning("Agent checkpoint invalid for run %s (%s)", row["id"], type(exc).__name__)
        finish(conn, row, "FAILED", "checkpoint_invalid")
        return row_for(conn, row["base_id"], row["id"])
    if row_for(conn, row["base_id"], row["id"])["cancel_requested"]:
        finish(conn, row, "CANCELLED", "cancelled", snapshot)
        return row_for(conn, row["base_id"], row["id"])
    updated = conn.execute("""
        UPDATE runs SET status='RECOVERABLE' , pause_requested=false, version=version+1, updated_at=clock_timestamp(),
                        events=events || %s WHERE id=%s AND status='RUNNING' AND NOT cancel_requested RETURNING *
    """, (lifecycle("RECOVERABLE", "owner_connection_lost", attempt_id=row["attempt_id"]),
          row["id"])).fetchone()
    if updated is None:
        finish(conn, row, "CANCELLED", "cancelled", snapshot)
        return row_for(conn, row["base_id"], row["id"])
    return updated


def get(base_id: int, run_id: UUID) -> dict:
    with connect() as conn:
        row = row_for(conn, base_id, run_id)
        if row["status"] == "RUNNING" and lock(conn, run_id):
            row = row_for(conn, base_id, run_id)
            if row["status"] == "RUNNING":
                row = mark_recoverable(conn, row)
        return public_run(conn, row)


class Execution:
    def __init__(self, conn, row):
        self.conn, self.run_id = conn, row["id"]
        self.base_id = row["base_id"]
        self.attempt_id = str(row["attempt_id"])
        self.input_text = row["input_text"]
        self.budget = row["budget"]
        self.policy = self.budget["policy"]

    def owner_stopped(self, *, for_update=False) -> bool:
        row = row_for(self.conn, self.base_id, self.run_id, for_update=for_update)
        return row["cancel_requested"] or row["status"] != "RUNNING" or str(row["attempt_id"]) != self.attempt_id

    def sync_counts(self, state):
        counts = usage(self.conn, self.run_id)
        state.update({key: counts[key] for key in ("tools", "retrievals", "chat_calls")})

    def blocked(self, state, name, attempts) -> str | None:
        if self.owner_stopped():
            return "cancelled"
        if agent.time_exhausted(state):
            return "time_budget"
        if attempts >= self.policy["attempt_limit"]:
            return "tool_retry_limit"
        remaining = agent.remaining(state)
        if name == "choose_refinement":
            usage = model_usage(attempts_for(self.conn, self.run_id), self.policy)
            if (remaining["chat_calls"] <= 0 or usage["remaining_input"] < self.policy["context"]
                    or usage["remaining_output"] < self.policy["output"]):
                return "model_budget"
        elif remaining["tools"] <= 0:
            return "tool_budget"
        elif name in agent.RETRIEVAL_TOOLS and remaining["retrievals"] <= 0:
            return "retrieval_budget"
        return None

    def rejection(self, state, node, name, call_id, reason):
        if reason != "model_budget":
            state["termination_reason"] = reason
        agent.event(state, node, "tool", now(), perf_counter(), tool_name=name, status="blocked",
                    execution="cancelled" if reason == "cancelled" else "blocked",
                    logical_tool_call_id=call_id, retryable=False, retry_decision=reason,
                    error_category=(Category.CANCELLED if reason == "cancelled" else Category.BUDGET_EXHAUSTED).value,
                    remaining_deadline_ms=round(agent.seconds_left(state) * 1000),
                    cancellation_requested=reason == "cancelled", cancellation_effective=reason == "cancelled")
        return None

    def record(self, state, node, name, payload, operation):
        argument_hash = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        # Re-checking the same immutable citation after a refined search should reuse its verdict.
        logical_step = 0 if name == "get_document_evidence" else state["steps"]
        call_id = hashlib.sha256(f"{logical_step}:{node}:{name}:{argument_hash}".encode()).hexdigest()
        reservation = {"input": self.policy["context"], "output": self.policy["output"]} if name == "choose_refinement" else None
        previous = self.conn.execute("SELECT * FROM tool_calls WHERE run_id=%s AND call_id=%s",
                                     (self.run_id, call_id)).fetchone()
        self.sync_counts(state)
        if self.owner_stopped():
            return self.rejection(state, node, name, call_id, "cancelled")
        if previous and previous["status"] == "COMMITTED":
            self.conn.execute("UPDATE tool_calls SET reused=reused+1 WHERE run_id=%s AND call_id=%s",
                              (self.run_id, call_id))
            error = previous["error_type"]
            self.apply_outcome(state, name, error, previous["error_category"])
            retrieval = (previous["result"] or {}).get("retrieval") if name == "search_knowledge" else None
            agent.event(state, node, "tool", now(), perf_counter(), tool_name=name, status="error" if error else "ok",
                        **({"tool_result_summary": {"retrieval": retrieval}} if retrieval else {}),
                        execution="reused", logical_tool_call_id=call_id, error_type=error,
                        error_category=previous["error_category"], retry_decision="reuse_committed")
            return previous["result"]

        number = previous["attempts"] if previous else 0
        if previous:
            event = self.conn.execute("""
                SELECT metadata FROM tool_attempts WHERE run_id=%s AND call_id=%s AND number=%s
            """, (self.run_id, call_id, number)).fetchone()
            retry_at = event["metadata"].get("retry_at", 0) if event else 0
        else:
            retry_at = 0
        while True:
            reason = self.blocked(state, name, number)
            if reason:
                return self.rejection(state, node, name, call_id, reason)
            while (delay := retry_at - time()) > 0:
                if delay >= agent.seconds_left(state):
                    return self.rejection(state, node, name, call_id, "time_budget")
                sleep(min(delay, .05))
                if self.owner_stopped():
                    return self.rejection(state, node, name, call_id, "cancelled")
            start, clock = now(), perf_counter()
            with self.conn.transaction():
                # Holding the row lock serializes admission with a concurrent cancel request.
                if self.owner_stopped(for_update=True):
                    return self.rejection(state, node, name, call_id, "cancelled")
                allowed = min(agent.seconds_left(state), self.policy["timeout"])
                if allowed <= 0:
                    return self.rejection(state, node, name, call_id, "time_budget")
                number += 1
                meta = {"tool_name": name, "timeout_ms": round(allowed * 1000), "phase": "started"}
                if reservation is not None:
                    meta["model_token_usage"] = token_charge(reservation)
                self.conn.execute("""
                    INSERT INTO tool_calls (run_id,call_id,tool_name,argument_hash,status,last_attempt_id)
                    VALUES (%s,%s,%s,%s,'STARTED',%s)
                    ON CONFLICT (run_id,call_id) DO UPDATE SET
                        attempts=tool_calls.attempts+1, last_attempt_id=EXCLUDED.last_attempt_id
                """, (self.run_id, call_id, name, argument_hash, self.attempt_id))
                self.conn.execute("""
                    INSERT INTO tool_attempts (run_id,call_id,number,attempt_id,metadata) VALUES (%s,%s,%s,%s,%s)
                """, (self.run_id, call_id, number, self.attempt_id, Jsonb(meta)))
            deadline = monotonic() + max(0, allowed - (perf_counter() - clock))
            result, error, actual_tokens = None, None, None
            try:
                if monotonic() >= deadline:
                    raise TimeoutError
                result, error, actual_tokens = operation(deadline)
            except Exception as exc:
                error = classify(exc, name)
            if monotonic() >= deadline and not (error and error.code == "sql_statement_cancelled"):
                result, error = None, Failure(Category.TIMEOUT, "attempt_deadline")
            self.sync_counts(state)
            fault_hook("before_tool_commit", name, str(self.run_id))
            with self.conn.transaction():
                cancelled = self.owner_stopped(for_update=True)
                if cancelled:
                    result, error = None, Failure(Category.CANCELLED, "cancelled")
                elif agent.time_exhausted(state):
                    result, error = None, Failure(Category.TIMEOUT, "run_deadline")
                delay = min(2.0, self.policy["backoff"] * 2 ** (number - 1))
                retry = bool(error and error.retryable and not self.blocked(state, name, number)
                             and delay < agent.seconds_left(state))
                retry_at = time() + delay if retry else 0
                meta.update(phase="completed", error_category=error.category.value if error else None,
                            error_type=error.code if error else None, retryable=error.retryable if error else False,
                            retry_decision="retry" if retry else "stop" if error else "success",
                            retry_at=retry_at, retry_delay_ms=round(delay * 1000) if retry else 0,
                            cancellation_requested=cancelled, cancellation_effective=cancelled,
                            remaining_deadline_ms=round(agent.seconds_left(state) * 1000),
                            remaining_budget=agent.remaining(state))
                if actual_tokens is not None:
                    meta["model_token_usage"] = actual_tokens
                if name == "search_knowledge" and not error and (retrieval := (result or {}).get("retrieval")):
                    meta["tool_result_summary"] = {"retrieval": retrieval}
                self.conn.execute("""
                    UPDATE tool_attempts SET completed_at=clock_timestamp(), metadata=%s
                    WHERE run_id=%s AND call_id=%s AND number=%s
                """, (Jsonb(meta), self.run_id, call_id, number))
                self.conn.execute("""
                    UPDATE tool_calls SET status=%s, result=%s, error_type=%s, error_category=%s,
                        completed_at=CASE WHEN %s THEN NULL ELSE clock_timestamp() END WHERE run_id=%s AND call_id=%s
                """, ("STARTED" if retry else "COMMITTED", Jsonb(result) if result is not None else None,
                      error.code if error else None, error.category if error else None, retry, self.run_id, call_id))
            trace_meta = {key: value for key, value in meta.items() if key not in {"remaining_budget", "retry_at", "phase"}}
            agent.event(state, node, "model" if reservation else "tool", start, clock,
                        status="error" if error else "ok", execution="retry" if number > 1 else "executed",
                        logical_tool_call_id=call_id, physical_attempt_number=number, **trace_meta)
            if retry:
                fault_hook("after_retry_record", name, str(self.run_id))
                continue
            fault_hook("after_tool_commit", name, str(self.run_id))
            self.apply_outcome(state, name, error.code if error else None, error.category if error else None)
            return result

    def apply_outcome(self, state, name, code, category):
        if code:
            state["errors"].append({"tool": name, "type": code})
        if category == Category.CANCELLED:
            state["termination_reason"] = "cancelled"
        elif agent.time_exhausted(state):
            state["termination_reason"] = "time_budget"
        elif category == Category.TIMEOUT and code != "sql_statement_cancelled":
            # Client timeout does not prove the remote worker has stopped.
            state["termination_reason"] = "tool_timeout_unconfirmed"

    def call_tool(self, state, node, name, payload):
        def invoke(deadline):
            value = agent.invoke_tool(name, payload, {**state, "operation_deadline": deadline})
            return value.model_dump(mode="json"), None, None

        result = self.record(state, node, name, payload, invoke)
        return RESULT_TYPES[name].model_validate(result) if result is not None else None

    def choose_refinement(self, state, allowed):
        if not self.budget["max_chat_calls"]:
            return allowed[0]
        reservation = {"input": self.policy["context"], "output": self.policy["output"]}

        def invoke(deadline):
            response = agent.refinement_request(allowed, timeout=max(.001, deadline - monotonic()),
                                                context=reservation["input"], output=reservation["output"])
            tokens = token_charge(reservation, response if isinstance(response, dict) else None)
            if any(tokens[f"charged_{direction}"] > reservation[direction] for direction in reservation):
                return None, Failure(Category.INTEGRITY_ERROR, "model_token_limit"), tokens
            try:
                return {"query": agent.validate_refinement(response, allowed)}, None, tokens
            except Exception as exc:
                return None, classify(exc, "choose_refinement"), tokens

        result = self.record(state, "plan_retrieval", "choose_refinement", {"allowed": allowed}, invoke)
        return result["query"] if result is not None else allowed[0]


def pause(base_id: int, run_id: UUID, version: int) -> dict:
    with connect() as conn:
        with conn.transaction():
            current = row_for(conn, base_id, run_id)
            pause_status = "RUNNING" if current["status"] == "RUNNING" else "INTERRUPTED"
            row = conn.execute("""
                UPDATE runs SET pause_requested=(status='RUNNING'),
                    status=CASE WHEN status='CREATED' THEN 'INTERRUPTED' ELSE status END,
                    version=version+1, events=events || %s, updated_at=clock_timestamp()
                WHERE id=%s AND base_id=%s AND version=%s AND status IN ('RUNNING','CREATED') RETURNING *
            """, (lifecycle(pause_status, "pause_requested", attempt_id=current["attempt_id"]),
                  run_id, base_id, version)).fetchone()
            if row is None:
                raise HTTPException(409, "运行状态已变化，请刷新")
        return public_run(conn, row)


def cancel(base_id: int, run_id: UUID, version: int) -> dict:
    with connect() as conn:
        with conn.transaction():
            row = row_for(conn, base_id, run_id, for_update=True)
            if row["status"] == "CANCELLED" or row["cancel_requested"]:
                return public_run(conn, row)
            if row["version"] != version or row["status"] in TERMINAL:
                raise HTTPException(409, "运行状态已变化或已经结束")
            effective = row["status"] != "RUNNING"
            row = conn.execute("""
                UPDATE runs SET cancel_requested=true, pause_requested=false,
                    status=CASE WHEN %s THEN 'CANCELLED' ELSE status END,
                    input_text=CASE WHEN %s THEN NULL ELSE input_text END,
                    seed=CASE WHEN %s THEN '[]'::jsonb ELSE seed END,
                    projection=CASE WHEN %s THEN projection || '{"termination_reason":"cancelled"}'::jsonb ELSE projection END,
                    version=version+1, events=events || %s, updated_at=clock_timestamp()
                WHERE id=%s RETURNING *
            """, (effective, effective, effective, effective,
                  lifecycle("CANCELLED" if effective else "RUNNING", "cancel_requested",
                            attempt_id=row["attempt_id"], cancellation_effective=effective), run_id)).fetchone()
        return public_run(conn, row)


def advance(base_id: int, run_id: UUID, version: int, one_step: bool = False) -> dict:
    with connect() as conn:
        row = row_for(conn, base_id, run_id)
        if row["status"] == "COMPLETED":
            return public_run(conn, row)
        if not lock(conn, run_id):
            raise HTTPException(409, "该运行已有执行者")
        row = row_for(conn, base_id, run_id)
        if row["status"] == "COMPLETED":
            return public_run(conn, row)
        if row["version"] != version or row["status"] in TERMINAL:
            raise HTTPException(409, "运行版本已变化或已失败")
        if row["status"] == "RUNNING":
            row = mark_recoverable(conn, row)
            if row["status"] in TERMINAL:
                return public_run(conn, row)
        if row["attempts"] >= 40:
            raise HTTPException(409, "运行已达到恢复次数上限")
        attempt_id = uuid4()
        row = conn.execute("""
            UPDATE runs SET status='RUNNING', attempt_id=%s, attempts=attempts+1,
                version=version+1, pause_requested=false, updated_at=clock_timestamp(), events=events || %s
            WHERE id=%s AND version=%s RETURNING *
        """, (attempt_id, lifecycle("RUNNING", "resumed" if row["attempts"] else "started",
                                    attempt_id=attempt_id, checkpoint_id=row["checkpoint_id"], next_node=row["next_node"],
                                    budget_before=public_run(conn, row)["remaining_budget"]), run_id, row["version"])).fetchone()
        if row is None:
            raise HTTPException(409, "运行状态已变化，请刷新")
        return execute_attempt(conn, row, one_step)


def execute_attempt(conn, row, one_step: bool) -> dict:
    try:
        if row["revision"] != EXECUTION_REVISION or row["settings_fingerprint"] != fingerprint():
            return finish(conn, row, "FAILED", "execution_version_changed")
        graph = agent.compile_graph(saver(conn), checkpoint_each_node=True)
        snapshot = get_snapshot(graph, row)
        if not snapshot.values:
            seed = row["seed"]
            history = seed["history"] if isinstance(seed, dict) else seed
            initial = agent.initial_state(str(row["id"]), row["base_id"], row["case_id"], row["turn_id"],
                                          history, row["budget"])
            if isinstance(seed, dict) and seed.get("check"):
                initial["followup_check"] = seed["check"]
            if row["budget"].get("incident_scope"):
                initial["incident_scope"] = row["budget"]["incident_scope"]
            if row["budget"].get("advanced_profile_id"):
                initial["advanced_profile_id"] = row["budget"]["advanced_profile_id"]
            initial["expires_at"] = row["expires_at"].timestamp()
        else:
            initial = None
        config = configure(row)
        owner = Execution(conn, row)
        while True:
            if snapshot.values and not snapshot.next:
                return finish(conn, row, "COMPLETED", "report_committed", snapshot)
            current = row_for(conn, row["base_id"], row["id"])
            if current["cancel_requested"]:
                return finish(conn, row, "CANCELLED", "cancelled", snapshot)
            if current["pause_requested"]:
                return finish(conn, row, "INTERRUPTED", "requested_boundary", snapshot)
            graph.invoke(initial, config, context=owner, durability="sync")
            initial = None
            snapshot = get_snapshot(graph, row)
            store_projection(conn, row, snapshot)
            completed = next((item["node_name"] for item in reversed(snapshot.values["trace"])
                              if item["kind"] == "node"), "")
            fault_hook("after_checkpoint", completed, str(row["id"]))
            if not snapshot.next:
                return finish(conn, row, "COMPLETED", "report_committed", snapshot)
            if one_step:
                return finish(conn, row, "INTERRUPTED", "single_step_boundary", snapshot)
    except (psycopg.OperationalError, psycopg.InterfaceError):
        # Losing the owning DB session invalidates any writer. A later request reconciles the checkpoint.
        raise HTTPException(503, "持久化连接中断，请查询运行状态")
    except Exception as exc:
        logger.warning("Agent run %s failed (%s)", row["id"], type(exc).__name__)
        return finish(conn, row_for(conn, row["base_id"], row["id"]), "FAILED", "execution_or_checkpoint_invalid")


if __name__ == "__main__":
    setup()
