"""Local, append-only review ledger for the independent M1 pilot questions."""

import fcntl
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[4]
QUESTIONS = ROOT / "datasets/m1-independent-pilot-candidates.jsonl"
SOURCES = ROOT / "datasets/m1-independent-source-candidates.json"
DEPENDENCIES = ROOT / "datasets/m1-independent-source-dependencies.json"
# Human names and notes stay in the ignored local data directory until controlled archiving.
EVENTS = ROOT / "data/m1-independent-pilot-review-events.jsonl"
ROLES = {"owner", "second", "adjudicator"}
DECISIONS = {"approved", "rejected", "pending"}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def question_version(question: dict) -> str:
    return sha256(json.dumps(question, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode())


def load_questions() -> tuple[list[dict], str]:
    try:
        data = QUESTIONS.read_bytes()
        rows = [json.loads(line) for line in data.splitlines() if line.strip()]
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "Pilot question file unavailable") from exc
    if len(rows) != 20 or len({row["id"] for row in rows}) != 20:
        raise HTTPException(409, "Pilot question IDs are incomplete or duplicated")
    return rows, sha256(data)


def _event_hash(event: dict) -> str:
    return sha256(json.dumps(event, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode())


def _read_locked(handle) -> list[dict]:
    handle.seek(0)
    data = handle.read()
    if data and not data.endswith("\n"):
        raise HTTPException(409, "Review history has an incomplete final record")
    result: list[dict] = []
    previous = "0" * 64
    for number, line in enumerate(data.splitlines(), 1):
        try:
            event = json.loads(line)
            digest = event.pop("event_hash")
            if event["sequence"] != number or event["previous_hash"] != previous or _event_hash(event) != digest:
                raise ValueError("hash chain mismatch")
            event["event_hash"] = digest
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(409, f"Review history failed integrity check at record {number}") from exc
        result.append(event)
        previous = digest
    return result


def history() -> list[dict]:
    if not EVENTS.exists():
        return []
    with EVENTS.open("r", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_SH)
        try:
            return _read_locked(handle)
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def latest_roles(events: list[dict], question_id: str, version: str, dataset_sha: str) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for event in events:
        if (event["question_id"] == question_id and event["question_version"] == version
                and event["dataset_sha256"] == dataset_sha):
            latest[event["role"]] = event
    return latest


def _verify_sources(question: dict) -> None:
    sources = json.loads(SOURCES.read_text())["sources"]
    dependencies = json.loads(DEPENDENCIES.read_text())["dependencies"]
    fixed = {item["id"]: item for item in sources + dependencies if item.get("local_original")}
    ids = {item["source_id"] for item in question["evidence"]} if question["answerable"] else set(
        question["negative_scope_source_ids"] + question["negative_scope_dependency_ids"])
    if not ids or not ids.issubset(fixed) or (not question["answerable"] and ids != set(fixed)):
        raise HTTPException(409, "Question source list is incomplete")
    for source_id in ids:
        item = fixed[source_id]
        data = (ROOT / item["local_original"]).read_bytes()
        if len(data) != item["bytes"] or sha256(data) != item["sha256"]:
            raise HTTPException(409, f"Source changed: {source_id}")
    for evidence in question["evidence"]:
        item = fixed[evidence["source_id"]]
        text = (ROOT / item["local_original"]).read_text()
        start, end = evidence["start"], evidence["end"]
        if (evidence["sha256"] != item["sha256"] or evidence["revision"] != item["revision"]
                or start < 0 or end <= start or text[start:end] != evidence["text"]):
            raise HTTPException(409, f"Evidence changed: {evidence['source_id']}")


def list_questions() -> dict:
    rows, dataset_sha = load_questions()
    events = history()
    questions = []
    for row in rows:
        version = question_version(row)
        roles = latest_roles(events, row["id"], version, dataset_sha)
        questions.append({**row, "question_version": version,
                          "review_progress": {role: role in roles for role in ROLES},
                          "needs_adjudication": ("owner" in roles and "second" in roles
                                                  and roles["owner"]["decision"] != roles["second"]["decision"])})
    return {"dataset_sha256": dataset_sha, "history_head": events[-1]["event_hash"] if events else None,
            "questions": questions}


def review_history(question_id: str) -> list[dict]:
    rows, dataset_sha = load_questions()
    row = next((item for item in rows if item["id"] == question_id), None)
    if row is None:
        raise HTTPException(404, "Pilot question not found")
    events = history()
    # The second reviewer must submit independently before seeing the owner's decision.
    current = latest_roles(events, question_id, question_version(row), dataset_sha)
    if "second" not in current:
        raise HTTPException(403, "History opens after the independent second review")
    return [event for event in events if event["question_id"] == question_id]


def submit(question_id: str, version: str, role: str, decision: str, actor: str,
           reason: str, verified: bool, *, account_id: str | None = None) -> dict:
    rows, dataset_sha = load_questions()
    row = next((item for item in rows if item["id"] == question_id), None)
    if row is None:
        raise HTTPException(404, "Pilot question not found")
    if version != question_version(row):
        raise HTTPException(409, "Question version changed; reload before reviewing")
    actor, reason = actor.strip(), reason.strip()
    if role not in ROLES or decision not in DECISIONS or not actor or not reason:
        raise HTTPException(422, "Role, decision, real reviewer name, and reason are required")
    if decision != "pending" and not verified:
        raise HTTPException(422, "Confirm source verification before approving or rejecting")
    if decision == "approved":
        try:
            _verify_sources(row)
        except (OSError, ValueError, KeyError) as exc:
            raise HTTPException(409, "Pinned source unavailable or invalid") from exc
    EVENTS.parent.mkdir(parents=True, exist_ok=True)
    with EVENTS.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            events = _read_locked(handle)
            roles = latest_roles(events, question_id, version, dataset_sha)
            if (role == "owner" and "second" in roles) or (role in {"second", "adjudicator"} and role in roles):
                raise HTTPException(409, "This review stage is closed; create a new question version for re-review")
            if role == "second":
                if "owner" not in roles or roles["owner"]["actor"].casefold() == actor.casefold():
                    raise HTTPException(422, "A different owner must review first")
            if role == "adjudicator":
                if ("owner" not in roles or "second" not in roles
                        or roles["owner"]["decision"] == roles["second"]["decision"]
                        or actor.casefold() in {roles["owner"]["actor"].casefold(),
                                                roles["second"]["actor"].casefold()}):
                    raise HTTPException(422, "Disagreement and an independent adjudicator are required")
            if role in roles and roles[role]["actor"].casefold() != actor.casefold():
                raise HTTPException(422, "A review role cannot silently change actor")
            event = {"sequence": len(events) + 1, "question_id": question_id, "question_version": version,
                     "dataset_sha256": dataset_sha, "role": role, "decision": decision, "actor": actor,
                     "reason": reason, "source_verified": verified,
                     **({"account_id": account_id} if account_id else {}),
                     "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     "previous_hash": events[-1]["event_hash"] if events else "0" * 64}
            event["event_hash"] = _event_hash(event)
            handle.seek(0, os.SEEK_END)
            handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
            return event
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
