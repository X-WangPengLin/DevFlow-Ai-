"""Opt-in rolling summaries. The model selects references; it cannot write facts."""
from hashlib import sha256
import re
from threading import BoundedSemaphore
from time import perf_counter
from urllib.error import URLError

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from psycopg.types.json import Jsonb

from devflow_rag import agent_harness as harness, knowledge, query_rewrite
from devflow_rag.context_budget import ContextLimit, encode, estimate, usage
from devflow_rag.core.config import get_settings

SYSTEM = ("Summarize older diagnostic conversation by selecting reference IDs from entries or prior. "
          "Include at least one selected ID for every new phase. Prioritize useful observations, explicit "
          "counterevidence, checks and subjects. Do not generate facts. Return JSON containing only refs.")
PROMPT_VERSION = "diagnosis-reference-v1"
SLOT = BoundedSemaphore(1)


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    refs: list[str] = Field(min_length=1, max_length=16)


def digest(value) -> str:
    return sha256(encode(value).encode()).hexdigest()


def require_storage(conn):
    if not conn.execute("SELECT to_regclass('conversation_messages') IS NOT NULL AS ready").fetchone()["ready"]:
        raise HTTPException(503, "会话摘要需要 0011 迁移")


def record(conn, session_id, phase: int, body: str | None):
    if body:
        conn.execute("INSERT INTO conversation_messages(session_id,phase,body) VALUES (%s,%s,%s)",
                     (session_id, phase, body))


def sources(conn, session_id):
    return conn.execute("""
        SELECT t.phase, t.input_kind, t.status, t.check_id, t.fingerprint, t.decision, m.body
        FROM human_turns t LEFT JOIN conversation_messages m USING(session_id,phase)
        WHERE t.session_id=%s AND t.decision IS NOT NULL ORDER BY t.phase
    """, (session_id,)).fetchall()


def fingerprint(rows) -> str:
    return digest([[row["phase"], row["fingerprint"], digest(row["body"]), digest(row["decision"])] for row in rows])


def projection(row: dict) -> list[dict]:
    phase = row["phase"]
    decision = row["decision"]
    report = decision.get("report") or {}
    entries = [{"id": f"{phase}:report", "phase": phase, "kind": "reported",
                "input_kind": row["input_kind"], "check_status": row["status"],
                "check_id": str(row["check_id"]) if row.get("check_id") else None}]
    for i, item in enumerate(report.get("observations", [])):
        entries.append({"id": f"{phase}:observation:{i}", "phase": phase,
                        "kind": {"AFFIRMED": "observed", "NEGATED": "counterevidence"}.get(item["polarity"], "reported"),
                        "subject": item["subject"], "predicate": item["predicate"],
                        "source_observation_id": item["observation_id"]})
    for i, candidate in enumerate(report.get("candidate_assessments", [])):
        if candidate["status"] in {"contradicted", "conflicted", "background"}:
            entries.append({"id": f"{phase}:candidate:{i}", "phase": phase, "kind": "historical_candidate",
                            "status": candidate["status"], "candidate_id": candidate["candidate_id"]})
    if plan := decision.get("graph", {}).get("check"):
        entries.append({"id": f"{phase}:check", "phase": phase, "kind": "historical_check",
                        "check_id": plan["check_id"], "subject": plan["subject"], "question": plan["question"]})
    return entries


def summarize(previous: dict | None, rows: list[dict], scope: dict | None) -> tuple[dict | None, dict]:
    settings = get_settings()
    start = perf_counter()
    schema = Selection.model_json_schema()
    entries = [item for row in rows for item in projection(row)]
    prior = previous["entries"] if previous else []
    fixed = {"scope": scope, "entries": entries, "prior": prior}
    message = ContextLimit(settings.conversation_context_tokens, 256).assemble(
        SYSTEM, fixed, {"messages": [message_ref(row) for row in rows if row["body"]]}, schema)
    info = {"called": False, "input_tokens": None, "output_tokens": None, "reason": None,
            "estimate": message["prompt_estimate"], "elapsed_ms": 0, "model": settings.chat_model}

    def finish(result=None, reason=None):
        return result, {**info, "reason": reason, "elapsed_ms": round((perf_counter() - start) * 1000, 2)}

    if not message["feasible"]:
        return finish(reason="budget_exhausted")
    try:
        tags = knowledge.ollama_models()
        model_digest = tags.get(settings.chat_model)
        if not model_digest:
            return finish(reason="model_unavailable")
        info["called"] = True
        result = knowledge._ollama("/api/chat", {"model": settings.chat_model, "stream": False, "think": False,
            "format": schema, "messages": [{"role": "system", "content": SYSTEM},
                                             {"role": "user", "content": encode(message["data"])}],
            "options": {"num_ctx": settings.conversation_context_tokens, "num_predict": 256,
                        "temperature": 0, "seed": 42}}, timeout=settings.conversation_summary_timeout)
        info.update(usage(result))
        if (result.get("done") is not True or result.get("done_reason") == "length"
                or (info["input_tokens"] or 0) + 256 > settings.conversation_context_tokens):
            return finish(reason="budget_or_incomplete")
        selected = Selection.model_validate_json(result["message"]["content"]).refs
    except ValidationError:
        return finish(reason="invalid_schema")
    except (TimeoutError, URLError, OSError) as exc:
        return finish(reason="timeout" if isinstance(getattr(exc, "reason", exc), TimeoutError) else "model_unavailable")
    except (ValueError, KeyError, TypeError, AttributeError):
        return finish(reason="invalid_response")
    refs = {item["id"]: item for item in [*prior, *entries]}
    if (len(set(selected)) != len(selected) or any(ref not in refs for ref in selected)
            or not {r["phase"] for r in rows}.issubset({refs[ref]["phase"] for ref in selected})):
        return finish(reason="invalid_references")
    # Preserve authoritative observation references across compression, irrespective of model selection.
    pinned = [item["id"] for item in [*prior, *entries] if item["kind"] in {"observed", "counterevidence"}]
    durable = [refs[ref] for ref in dict.fromkeys([*pinned, *selected])]
    return finish({"entries": durable, "selected_refs": selected, "model_version": model_digest,
                   "prompt_version": PROMPT_VERSION, "scope": scope, "validation_status": "verified_references"})


def message_ref(row: dict) -> dict:
    return {"phase": row["phase"], "kind": row["input_kind"], "text": row["body"]}


def view_context(view: dict, rows: list[dict], summary: dict | None, attempt: dict | None) -> dict:
    settings = get_settings()
    report = next((r["report"] for r in reversed(view["reports"])), {})
    # Canonical fields only. The model's output never becomes an observation.
    observations = [{k: item[k] for k in ("subject", "predicate", "status", "observation_ids")}
                    for item in report.get("observation_states", [])]
    candidates = [{"subject": support["subject"], "candidate_id": item["candidate_id"],
                   "status": item["status"], "observation_ids": support["observation_ids"]}
                  for item in report.get("candidate_assessments", []) for support in item.get("supports", [])]
    latest = {"observations": observations, "candidates": candidates, "scope": view.get("incident_scope"),
              "open_check": view["check"]["question"] if view.get("check") else None}
    messages = [message_ref(row) for row in rows if row["body"]]
    recent = messages[-settings.conversation_recent_turns:]
    pure = {"authority": latest, "messages": messages}
    assembled = ContextLimit(settings.conversation_context_tokens, 256).assemble(
        "", {"authority": latest}, {"messages": list(reversed(recent)),
                                      "summary_refs": summary["entries"] if summary else []})
    return {"summary": summary, "attempt": attempt, "authority": latest, "recent": recent, "history": messages,
            "trigger_threshold": settings.conversation_summary_threshold,
            "before_estimate": estimate(encode(pure)), "after_estimate": estimate(encode(assembled["data"])),
            "budget": {k: v for k, v in assembled.items() if k != "data"}}


def inspect(view: dict, *, refresh: bool = False) -> dict:
    if not view.get("conversation_enabled"):
        return {"status": "disabled"}
    settings = get_settings()
    session_id = view["diagnosis_session_id"]
    with harness.connect() as conn:
        require_storage(conn)
        rows = sources(conn, session_id)
        saved = conn.execute("""SELECT version,covered_phase,fingerprint,payload,created_at
                                FROM conversation_summaries WHERE session_id=%s ORDER BY version DESC LIMIT 1""",
                             (session_id,)).fetchone()
        previous = None
        if saved:
            covered = [row for row in rows if row["phase"] <= saved["covered_phase"]]
            if fingerprint(covered) == saved["fingerprint"]:
                previous = {**saved["payload"], "version": saved["version"], "covered_phase": saved["covered_phase"],
                            "source_fingerprint": saved["fingerprint"], "created_at": saved["created_at"]}
        older = rows[:-settings.conversation_recent_turns]
        older_digest = fingerprint(older)
        attempt = conn.execute("SELECT payload FROM conversation_summary_attempts WHERE session_id=%s AND fingerprint=%s",
                               (session_id, older_digest)).fetchone()
        reason = "history_changed" if saved and not previous else "below_threshold"
        status = "ready" if previous else "pending"
        enough = bool(older) and estimate(encode([message_ref(row) for row in rows])) > settings.conversation_summary_threshold
        changed = bool(older) and (not previous or older[-1]["phase"] > previous["covered_phase"])
        if view.get("expired"):
            return {"status": "expired", "reason": "session_expired",
                    **view_context(view, rows, previous, attempt["payload"] if attempt else None)}
        if enough and changed and not attempt and refresh:
            if not SLOT.acquire(blocking=False):
                reason = "summary_busy"
            else:
                try:
                    lock = conn.execute("SELECT pg_try_advisory_lock(hashtextextended(%s,19545)) AS acquired",
                                        (session_id,)).fetchone()["acquired"]
                    if not lock:
                        reason = "summary_busy"
                    else:
                        if conn.execute("SELECT 1 FROM conversation_summary_attempts WHERE session_id=%s AND fingerprint=%s",
                                        (session_id, older_digest)).fetchone():
                            reason = "concurrent_update"
                        else:
                            remaining = [row for row in older if not previous or row["phase"] > previous["covered_phase"]]
                            proposal, attempt_info = summarize(previous, remaining, view.get("incident_scope"))
                            with conn.transaction():
                                conn.execute("SELECT id FROM diagnosis_sessions WHERE id=%s FOR UPDATE", (session_id,))
                                actual = sources(conn, session_id)
                                newest = conn.execute("SELECT max(version) AS version FROM conversation_summaries WHERE session_id=%s",
                                                      (session_id,)).fetchone()["version"]
                                if fingerprint(actual) != fingerprint(rows) or newest != (saved["version"] if saved else None):
                                    proposal = None
                                    attempt_info["reason"] = "history_changed_during_summary"
                                conn.execute("""INSERT INTO conversation_summary_attempts VALUES (%s,%s,%s)
                                                ON CONFLICT DO NOTHING""", (session_id, older_digest, Jsonb(attempt_info)))
                                if proposal:
                                    proposal.update(covered_start=older[0]["phase"],
                                                    source_messages=[row["phase"] for row in older if row["body"]],
                                                    source_reports=[row["phase"] for row in older
                                                                    if row["decision"].get("report")],
                                                    usage=attempt_info)
                                    version = (saved["version"] if saved else 0) + 1
                                    inserted = conn.execute("""INSERT INTO conversation_summaries(session_id,version,
                                                          covered_phase,fingerprint,payload) VALUES (%s,%s,%s,%s,%s)
                                                          RETURNING created_at""",
                                                         (session_id, version, older[-1]["phase"], older_digest,
                                                          Jsonb(proposal))).fetchone()
                                    previous = {**proposal, "version": version, "covered_phase": older[-1]["phase"],
                                                "source_fingerprint": older_digest, "created_at": inserted["created_at"]}
                            attempt = {"payload": attempt_info}
                            reason = attempt_info["reason"] or "threshold_exceeded"
                            status = "ready" if proposal or previous else "degraded"
                finally:
                    SLOT.release()
        elif attempt:
            reason = attempt["payload"]["reason"] or "summary_reused"
            status = "ready" if previous else "degraded"
        elif previous:
            reason = "summary_reused"
        return {"status": status, "reason": reason,
                **view_context(view, rows, previous, attempt["payload"] if attempt else None)}


def rewrite_question(question: str, context: dict, mode: str, *, deadline=None) -> dict:
    if mode == "none" or context["status"] in {"disabled", "expired"}:
        return query_rewrite.rewrite(question, **({"deadline": deadline} if deadline is not None else {}))
    summary = context.get("summary") if mode == "summary" else None
    selected = summary["entries"] if summary else []
    # Recent raw turns can resolve explicit names; older subjects need verified summary references.
    authority = context["authority"]
    report = {"observation_schema": 2, "observation_states": authority["observations"]}
    subjects = query_rewrite.from_report(report)
    names = " ".join(row["text"] for row in context["recent"]).casefold()
    referenced = {(item["subject"].get("name"), item["subject"].get("namespace"))
                  for item in selected if item.get("subject")}
    if len(subjects) == 1:
        kind, name, _, namespace = subjects[0].label.split()
        qualified = rf"(?<![\w.-]){re.escape(namespace)}/{re.escape(name)}(?![\w.-])"
        explicit = rf"\b{kind}\s+{re.escape(name)}\s+namespace\s+{re.escape(namespace)}(?![\w.-])"
        if not re.search(qualified + "|" + explicit, names) and (name, namespace) not in referenced:
            subjects = []
    return query_rewrite.rewrite(question, tuple(subjects), conversation={
        "authority": authority, "recent": context["recent"], "summary_refs": selected}, **({"deadline": deadline, "deterministic_subject": True} if deadline is not None else {}))
