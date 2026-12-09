"""Save report snapshots while keeping submitted log text out of storage."""

import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import DateTime, ForeignKey, JSON, String, select, text
from sqlalchemy.orm import Mapped, mapped_column

from devflow_rag import diagnosis, knowledge, observations
from devflow_rag.core.database import Base, SessionLocal


class DiagnosisCase(Base):
    __tablename__ = "diagnosis_cases"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    base_id: Mapped[int] = mapped_column(ForeignKey("knowledge_bases.id"))
    title: Mapped[str] = mapped_column(String(120))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DiagnosisRun(Base):
    __tablename__ = "diagnosis_runs"

    case_id: Mapped[str] = mapped_column(ForeignKey("diagnosis_cases.id", ondelete="CASCADE"), primary_key=True)
    revision: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    report: Mapped[dict] = mapped_column(JSON)


def case_summary(case: DiagnosisCase) -> dict:
    return {"id": case.id, "title": case.title, "base_id": case.base_id, "updated_at": case.updated_at}


def latest_run(session, case_id: str) -> DiagnosisRun:
    return session.scalars(select(DiagnosisRun).where(DiagnosisRun.case_id == case_id)
                           .order_by(DiagnosisRun.revision.desc()).limit(1)).one()


def list_cases(owner_id=None) -> list[dict]:
    statement = select(DiagnosisCase).order_by(DiagnosisCase.updated_at.desc(), DiagnosisCase.id).limit(50)
    if owner_id is not None:
        statement = statement.where(text("diagnosis_cases.base_id IN (SELECT base_id FROM devflow_base_owners WHERE account_id=:owner)")
                                    .bindparams(owner=owner_id))
    with SessionLocal() as session:
        cases = session.scalars(statement).all()
        return [case_summary(case) for case in cases]


def get_case(case_id: str) -> dict:
    with SessionLocal() as session:
        case = session.get(DiagnosisCase, case_id)
        if case is None:
            raise HTTPException(404, "诊断案例不存在")
        runs = session.scalars(select(DiagnosisRun).where(DiagnosisRun.case_id == case_id)
                               .order_by(DiagnosisRun.revision.desc())).all()
        return {**case_summary(case), "runs": [
            {"revision": run.revision, "created_at": run.created_at, "report": run.report} for run in runs
        ]}


def add_case(base_id: int, title: str, observation: str) -> dict:
    with SessionLocal() as session:
        if session.get(knowledge.KnowledgeBase, base_id) is None:
            raise HTTPException(404, "知识库不存在")
    case_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    report = diagnosis.report_for_observations(base_id, observation, [], 1, now, case_id)
    with SessionLocal.begin() as session:
        session.add(DiagnosisCase(id=case_id, base_id=base_id, title=title, updated_at=now))
        session.flush()
        session.add(DiagnosisRun(case_id=case_id, revision=1, created_at=now, report=report))
    return get_case(case_id)


def add_followup(case_id: str, expected_revision: int, observation: str) -> dict:
    with SessionLocal() as session:
        case = session.get(DiagnosisCase, case_id)
        if case is None:
            raise HTTPException(404, "诊断案例不存在")
        previous = latest_run(session, case_id)
        if previous.revision != expected_revision:
            raise HTTPException(409, "已有更新的诊断，请重新打开案例")
        base_id = case.base_id
        runs = session.scalars(select(DiagnosisRun).where(DiagnosisRun.case_id == case_id)
                               .order_by(DiagnosisRun.revision)).all()
        history = observation_history(runs)

    revision = expected_revision + 1
    now = datetime.now(timezone.utc)
    report = diagnosis.report_for_observations(base_id, observation, history, revision, now, case_id)
    with SessionLocal.begin() as session:
        case = session.get(DiagnosisCase, case_id, with_for_update=True)
        if case is None:
            raise HTTPException(404, "诊断案例不存在")
        if latest_run(session, case_id).revision != expected_revision:
            raise HTTPException(409, "已有更新的诊断，请重新打开案例")
        case.updated_at = now
        session.add(DiagnosisRun(case_id=case_id, revision=revision, created_at=now, report=report))
    return get_case(case_id)


def observation_history(runs: list[DiagnosisRun]) -> list[dict]:
    history = []
    for run in runs:
        if run.report.get("observation_schema") == 2:
            history.extend(run.report["observations"])
            continue
        # The latest legacy snapshot already summarizes all earlier legacy rounds.
        history = [
            {"case_id": run.case_id, "turn_id": signal.get("observed_in", run.revision),
             "observation_id": f"legacy:{run.revision}:{index}", "subject": observations.scope(),
             "predicate": signal["symptom"], "polarity": "AFFIRMED", "reason": "legacy_snapshot",
             "resolution": "unspecified", "explicit_current": False,
             "source_text": None, "source_span": {"start": None, "end": None, "line": signal["line"]},
             "created_at": run.created_at.isoformat()}
            for index, signal in enumerate(run.report["observed_signals"], 1)
        ]
    return history
