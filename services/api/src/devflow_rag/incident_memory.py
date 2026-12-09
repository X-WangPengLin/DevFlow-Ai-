"""Scoped, versioned incident memory written only through human-facing routes."""

import hashlib
import json
import logging
import math
import re
from time import monotonic
from typing import Annotated, Literal
from urllib.request import urlopen
from uuid import UUID, uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import text

from devflow_rag import knowledge, observations
from devflow_rag.core.config import get_settings

logger = logging.getLogger(__name__)
Product = Literal["Kubernetes", "Docker", "NGINX"]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=500)]
SIGNALS = ("CrashLoopBackOff", "FailedScheduling", "镜像拉取失败", "HTTP 502")
SENSITIVE = re.compile(
    r"(?i)(?:\b(?:password|passwd|token|api[_ -]?key|client[_ -]?secret|access[_ -]?key)\s*[:=]\s*\S+"
    r"|\b(?:bearer|basic)\s+[a-z0-9+/_.=-]{8,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|[a-z]+://[^\s/@]+:[^\s/@]+@|\b(?:ghp_|AKIA)[a-z0-9_]{12,}|eyJ[a-z0-9_-]+\.[a-z0-9_-]+\.[a-z0-9_-]+)"
)
CARD_FIELDS = """
    incident_id, version, base_id, session_id, case_id, report_version, report_sha256,
    product, product_version, environment, signals, subject, content, evidence_refs,
    status, confirmed_by, confirmed_at, revocation, index_status, embedding_model,
    embedding_version, created_at
"""


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product: Product
    product_version: Short | None = None
    environment: Short | None = None


class LookupInput(Scope):
    query: Note
    signals: list[Literal["CrashLoopBackOff", "FailedScheduling", "镜像拉取失败", "HTTP 502"]] = Field(min_length=1, max_length=4)
    top_k: int = Field(default=3, ge=1, le=5)


class LookupResult(BaseModel):
    incidents: list[dict]


class Archive(Scope):
    request_id: UUID
    session_id: UUID | None = None
    case_id: UUID | None = None
    report_version: int = Field(ge=1)
    subject_index: int = Field(ge=0, le=100)
    symptom_summary: Note
    cause: Note
    confirmation_evidence: Note
    verified_checks: Note
    resolution: Note | None = None
    verification: Note | None = None
    applicability: Note
    exclusions: Note | None = None
    confirmed_by: Short
    confirm: bool = False
    redacted: bool = False
    expected_version: int | None = Field(None, ge=1)


class Revoke(BaseModel):
    expected_version: int = Field(ge=1)
    actor: Short
    reason: Note


def presentation(row: dict) -> dict:
    return {**row, "incident_id": str(row["incident_id"]),
            "session_id": str(row["session_id"]) if row["session_id"] else None}


def json_digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def verify_redaction(values) -> None:
    if any(SENSITIVE.search(value) for value in values if value):
        raise HTTPException(422, "请先移除凭据或敏感配置")


def report_source(conn, base_id: int, form: Archive) -> tuple[dict, str | None]:
    if form.session_id:
        row = conn.execute("""
            SELECT s.case_id, t.decision->'report' AS report
            FROM diagnosis_sessions s JOIN human_turns t ON s.id=t.session_id
            WHERE s.base_id=%s AND s.id=%s AND t.phase=%s AND t.run_id IS NOT NULL
        """, (base_id, form.session_id, form.report_version)).fetchone()
        if row and form.case_id and str(form.case_id) != row["case_id"]:
            row = None
    elif form.case_id:
        row = conn.execute("""
            SELECT c.id AS case_id, r.report FROM public.diagnosis_cases c
            JOIN public.diagnosis_runs r ON r.case_id=c.id
            WHERE c.base_id=%s AND c.id=%s AND r.revision=%s
        """, (base_id, str(form.case_id), form.report_version)).fetchone()
    else:
        raise HTTPException(422, "请选择案例或会话报告版本")
    if not row or not row["report"]:
        raise HTTPException(404, "当前知识库没有该报告版本")
    return row["report"], row["case_id"]


def materialize(base_id: int, report: dict, form: Archive) -> tuple[dict, list[str], dict, list[dict], str]:
    if not form.redacted:
        raise HTTPException(422, "请确认仅提交脱敏摘要")
    if form.confirm and form.resolution and not form.verification:
        raise HTTPException(422, "请记录处理结果是否经过验证")
    states = report.get("observation_states", [])
    if form.subject_index >= len(states) or states[form.subject_index]["status"] != "ACTIVE":
        raise HTTPException(422, "请选择报告中的活动故障主体")
    selected = states[form.subject_index]
    subject = selected["subject"]
    if subject["type"] == "ambiguous":
        raise HTTPException(422, "请先明确故障主体")
    signals = list(dict.fromkeys(item["predicate"] for item in states
                                 if item["status"] == "ACTIVE" and observations.subject_key(item["subject"]) ==
                                 observations.subject_key(subject) and item["predicate"] in SIGNALS))
    if not signals or (any(signal != "HTTP 502" for signal in signals) and form.product != "Kubernetes"):
        raise HTTPException(422, "产品与报告故障信号不匹配")
    content = form.model_dump(include={"symptom_summary", "cause", "confirmation_evidence", "verified_checks",
                                      "resolution", "verification", "applicability", "exclusions"})
    verify_redaction([*content.values(), form.confirmed_by, form.product_version, form.environment])
    evidence = []
    deadline = monotonic() + 10
    numbers = {item["evidence_number"] for item in report.get("candidate_assessments", [])
               if item["symptom"] in signals and item.get("evidence_number") and
               any(value["subject"] == subject for value in item.get("supports", []))}
    for source in report.get("evidence", []):
        if source["number"] not in numbers:
            continue
        original = knowledge.source_text(source["document_id"], source["page"], base_id=base_id, deadline=deadline)
        if (original["sha256"] != source["sha256"] or original["page"] != source["page"]
                or original["text"][source["source_start"]:source["source_end"]] != source["excerpt"]):
            raise HTTPException(409, "报告引用与原件不一致")
        evidence.append({key: source[key] for key in ("document_id", "filename", "sha256", "page",
                                                     "source_start", "source_end", "source_url")})
    summary = " | ".join([form.product, " ".join(signals), form.symptom_summary, form.cause,
                          form.verified_checks, form.applicability])
    return subject, signals, content, evidence, summary


def vector_and_revision(query: str, deadline: float) -> tuple[str, str, str]:
    settings = get_settings()
    model = settings.embedding_model

    def revision():
        with urlopen(settings.ollama_url.rstrip("/") + "/api/tags", timeout=knowledge._remaining(deadline)) as response:
            models = json.load(response)["models"]
        digest = next((item["digest"] for item in models if item.get("name") == model), None)
        if not digest:
            raise ValueError("missing embedding revision")
        return digest

    before = revision()
    vector = knowledge._embed([query], timeout=knowledge._remaining(deadline))[0]
    if before != revision() or not all(math.isfinite(value) for value in vector):
        raise ValueError("invalid embedding revision or output")
    return json.dumps(vector, separators=(",", ":")), model, before


def scoped_rows(conn, base_id: int, incident_id: UUID) -> list[dict]:
    rows = conn.execute(f"""
        SELECT {CARD_FIELDS} FROM incident_versions WHERE base_id=%s AND incident_id=%s
        ORDER BY version DESC
    """, (base_id, incident_id)).fetchall()
    if not rows:
        raise HTTPException(404, "当前知识库没有该记忆案例")
    return rows


def ready(conn):
    if not conn.execute("SELECT to_regclass('incident_versions') IS NOT NULL AS ready").fetchone()["ready"]:
        raise HTTPException(503, "案例记忆需要 0008 迁移")


def list_incidents(base_id: int) -> list[dict]:
    from devflow_rag import agent_harness as harness

    with harness.connect() as conn:
        ready(conn)
        rows = conn.execute(f"""
            SELECT DISTINCT ON (incident_id) {CARD_FIELDS} FROM incident_versions
            WHERE base_id=%s ORDER BY incident_id, version DESC LIMIT 100
        """, (base_id,)).fetchall()
    return [presentation(row) for row in rows]


def versions(base_id: int, incident_id: UUID) -> list[dict]:
    from devflow_rag import agent_harness as harness

    with harness.connect() as conn:
        ready(conn)
        return [presentation(row) for row in scoped_rows(conn, base_id, incident_id)]


def archive(base_id: int, form: Archive, incident_id: UUID | None = None, *, account_id: UUID | None = None) -> dict:
    from devflow_rag import agent_harness as harness

    digest_input = {"form": form.model_dump(mode="json"), "target": str(incident_id)}
    if account_id:
        digest_input["account_id"] = str(account_id)
    digest = json_digest(digest_input)
    with harness.connect() as conn:
        ready(conn)
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 29072))", (str(form.request_id),))
            old_request = conn.execute(f"""
                SELECT {CARD_FIELDS},request_sha256 FROM incident_versions WHERE base_id=%s AND request_id=%s
            """, (base_id, form.request_id)).fetchone()
            if old_request:
                if old_request.pop("request_sha256") != digest:
                    raise HTTPException(409, "提交编号已被其他归档使用")
                return presentation(old_request)
            version = 1
            if incident_id:
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 29073))", (str(incident_id),))
                current = scoped_rows(conn, base_id, incident_id)[0]
                if current["version"] != form.expected_version:
                    raise HTTPException(409, "案例版本已变化")
                version = current["version"] + 1
                if not form.confirm and current["status"] == "CONFIRMED":
                    raise HTTPException(422, "请明确确认修订后再替换有效版本")
            report, case_id = report_source(conn, base_id, form)
            subject, signals, content, evidence, summary = materialize(base_id, report, form)
            if account_id and form.confirm:
                content["confirmed_account_id"] = str(account_id)
            if version > 1:
                conn.execute("""
                    UPDATE incident_versions SET status='SUPERSEDED'
                    WHERE incident_id=%s AND version=%s AND status IN ('CONFIRMED','DRAFT')
                """, (incident_id, version - 1))
            row = conn.execute(f"""
                INSERT INTO incident_versions (
                    incident_id,version,base_id,session_id,case_id,report_version,report_sha256,
                    request_id,request_sha256,product,product_version,environment,signals,subject,content,evidence_refs,
                    status,confirmed_by,confirmed_at,summary,index_status
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING {CARD_FIELDS}
            """, (incident_id or uuid4(), version, base_id, form.session_id, case_id, form.report_version,
                  json_digest(report), form.request_id, digest, form.product, form.product_version, form.environment,
                  signals, Jsonb(subject), Jsonb(content), Jsonb(evidence), "CONFIRMED" if form.confirm else "DRAFT",
                  form.confirmed_by if form.confirm else None, harness.now() if form.confirm else None, summary,
                  "PENDING" if form.confirm else "UNINDEXED")).fetchone()
    return index_version(base_id, row["incident_id"], version) if form.confirm else presentation(row)


def index_version(base_id: int, incident_id: UUID, version: int) -> dict:
    from devflow_rag import agent_harness as harness

    with harness.connect() as conn:
        ready(conn)
        row = conn.execute(f"""
            SELECT {CARD_FIELDS}, summary FROM incident_versions
            WHERE base_id=%s AND incident_id=%s AND version=%s
        """, (base_id, incident_id, version)).fetchone()
        if not row:
            raise HTTPException(404, "当前知识库没有该案例版本")
        if row["status"] != "CONFIRMED":
            raise HTTPException(409, "只有有效确认的版本可以建立索引")
        if row["index_status"] == "READY":
            row.pop("summary")
            return presentation(row)
        try:
            vector, model, revision = vector_and_revision(row["summary"], monotonic() + 12)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning("Incident embedding failed (%s)", type(exc).__name__)
            conn.execute("""
                UPDATE incident_versions SET index_status='FAILED'
                WHERE base_id=%s AND incident_id=%s AND version=%s AND status='CONFIRMED' AND index_status<>'READY'
            """, (base_id, incident_id, version))
        else:
            conn.execute("""
                UPDATE incident_versions SET index_status='READY', embedding=%s::public.vector,
                    embedding_model=%s, embedding_version=%s
                WHERE base_id=%s AND incident_id=%s AND version=%s AND status='CONFIRMED' AND index_status<>'READY'
            """, (vector, model, revision, base_id, incident_id, version))
        return presentation(next(item for item in scoped_rows(conn, base_id, incident_id) if item["version"] == version))


def revoke(base_id: int, incident_id: UUID, form: Revoke, *, account_id: UUID | None = None) -> dict:
    from devflow_rag import agent_harness as harness

    verify_redaction([form.actor, form.reason])
    with harness.connect() as conn:
        ready(conn)
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 29073))", (str(incident_id),))
            current = scoped_rows(conn, base_id, incident_id)[0]
            if current["version"] != form.expected_version or current["status"] != "CONFIRMED":
                raise HTTPException(409, "只有当前有效确认版本可以撤销")
            row = conn.execute(f"""
                UPDATE incident_versions SET status='REVOKED', revocation=%s
                WHERE incident_id=%s AND version=%s RETURNING {CARD_FIELDS}
            """, (Jsonb({"actor": form.actor, "reason": form.reason, "at": harness.now().isoformat(),
                          **({"account_id": str(account_id)} if account_id else {})}),
                  incident_id, form.expected_version)).fetchone()
        return presentation(row)


def lookup(base_id: int, request: LookupInput, deadline: float) -> list[dict]:
    verify_redaction([request.query])
    params = {"base": base_id, "product": request.product, "signals": request.signals,
              "version": request.product_version, "environment": request.environment, "limit": request.top_k}
    criteria = """base_id=:base AND product=:product AND signals && CAST(:signals AS text[])
        AND status='CONFIRMED' AND index_status='READY'
        AND (product_version IS NULL OR CAST(:version AS text) IS NULL OR product_version=:version)
        AND (environment IS NULL OR CAST(:environment AS text) IS NULL OR environment=:environment)"""
    with knowledge.SessionLocal() as session:
        knowledge._statement_timeout(session, deadline)
        exists = session.execute(text(f"SELECT EXISTS(SELECT 1 FROM agent_checkpoint.incident_versions WHERE {criteria})"), params).scalar_one()
    if not exists:
        return []
    vector, model, revision = vector_and_revision(request.query, deadline)
    params.update(vector=vector, model=model, revision=revision)
    with knowledge.SessionLocal() as session:
        knowledge._statement_timeout(session, deadline)
        rows = session.execute(text(f"""
            SELECT {CARD_FIELDS}, 1 - (embedding <=> CAST(:vector AS vector)) AS score
            FROM agent_checkpoint.incident_versions WHERE {criteria}
              AND embedding_model=:model AND embedding_version=:revision
            ORDER BY embedding <=> CAST(:vector AS vector), incident_id LIMIT :limit
        """), params).mappings().all()
    results = []
    for row in rows:
        mismatch = [label for label, value, archived in [
            ("版本待核对", request.product_version, row["product_version"]),
            ("环境待核对", request.environment, row["environment"])] if not value or not archived]
        results.append({**presentation(dict(row)), "source_type": "incident_memory",
                        "similar_signals": [signal for signal in request.signals if signal in row["signals"]],
                        "mismatch_conditions": mismatch})
    return results


def current_statuses(conn, base_id: int, reports: list[dict]) -> dict[str, str]:
    identities = {(UUID(ref["incident_id"]), ref["version"]) for report in reports
                  for ref in report.get("incident_experience", [])}
    if not identities:
        return {}
    statuses = {}
    for incident_id, version in identities:
        row = conn.execute("""
            SELECT status FROM incident_versions WHERE base_id=%s AND incident_id=%s AND version=%s
        """, (base_id, incident_id, version)).fetchone()
        statuses[f"{incident_id}:{version}"] = row["status"] if row else "UNAVAILABLE"
    return statuses
