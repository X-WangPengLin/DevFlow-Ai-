from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, File, Form, UploadFile
from fastapi.responses import FileResponse
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.exc import SQLAlchemyError
from psycopg import Error as PostgresError

from devflow_rag.core.database import check_database
from devflow_rag.deployment import readiness
from devflow_rag import access, agent_harness, diagnosis_session, incident_memory, conversation_summary, query_retrieval, query_rewrite
from devflow_rag.core.database import SessionLocal
from devflow_rag import parent_child_index, parent_child_retrieval, evidence_packing, packed_answer, advanced_rag
from devflow_rag import diagnosis, diagnosis_agent, diagnosis_cases, knowledge, review_queue, pilot_review, m1_candidate_audit, retrieval_lab

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/db")
def database_health() -> dict[str, str]:
    try:
        check_database()
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return {"status": "ok"}


@router.get("/health/models")
def models_health() -> dict:
    return knowledge.model_status()


@router.get("/health/ready")
def ready():
    return readiness()


class BaseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class Query(BaseModel):
    question: str = Field(min_length=2, max_length=2000)


class CompareQuery(Query):
    top_k: int = Field(default=5, ge=1, le=10)
    product: str | None = Field(default=None, max_length=120)
    product_version: str | None = Field(default=None, max_length=80)
    cross_encoder: bool = False
    include_candidates: bool = False


class RewriteComparisonQuery(CompareQuery):
    strategy: query_rewrite.Strategy = "original"
    case_id: UUID | None = None


class ParentChildComparisonQuery(CompareQuery):
    profile_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    rerank_heading: bool = False


class PackedAnswerQuery(ParentChildComparisonQuery):
    session_id: UUID | None = None
    mode: evidence_packing.Mode = "packed"
    evidence_tokens: int = Field(default=6200, ge=128, le=7500)
    rewrite: bool = False


class DiagnosisRequest(BaseModel):
    observation: str = Field(min_length=2, max_length=4000)

class DiagnosisAgentRequest(DiagnosisRequest):
    case_id: UUID | None = None


class AgentRunVersion(BaseModel):
    version: int = Field(ge=1)


class AdvanceAgentRun(AgentRunVersion):
    one_step: bool = False


class DiagnosisCaseRequest(DiagnosisRequest):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class DiagnosisFollowupRequest(DiagnosisRequest):
    expected_revision: int = Field(ge=1)


class ReviewUpdate(BaseModel):
    status: str
    reviewer: str = Field(default="", max_length=120)
    notes: str = Field(default="", max_length=2000)
    verified: bool = False


class PilotReviewUpdate(BaseModel):
    question_version: str = Field(min_length=64, max_length=64)
    role: str
    decision: str
    actor: str = Field(min_length=1, max_length=120)
    reason: str = Field(min_length=1, max_length=2000)
    verified: bool = False


class SimpleReviewUpdate(BaseModel):
    decision: str
    actor: str = Field(min_length=1, max_length=120)
    version: str = Field(min_length=64, max_length=64)
    note: str = Field(default="", max_length=2000)


@router.get("/api/evaluation/simple")
def simple_review_questions() -> dict:
    try:
        return {**m1_candidate_audit.review_items(), "baseline": m1_candidate_audit.baseline_status()}
    except (OSError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/api/evaluation/simple/baseline")
def simple_baseline_status() -> dict:
    return m1_candidate_audit.baseline_status()


@router.get("/api/evaluation/simple/report")
def simple_review_report() -> FileResponse:
    return FileResponse(m1_candidate_audit.write_simple_report(), media_type="text/markdown; charset=utf-8", filename="m1-review-summary.md")


@router.get("/api/evaluation/simple/baseline/report")
def simple_baseline_report() -> FileResponse:
    status = m1_candidate_audit.baseline_status()
    if status.get("state") != "complete":
        raise HTTPException(409, "基线报告尚未生成")
    try:
        m1_candidate_audit.admitted()
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return FileResponse(status["report"], media_type="text/markdown; charset=utf-8", filename="m1-development-baseline.md")


@router.post("/api/evaluation/simple/baseline/run", status_code=202)
def retry_simple_baseline(background_tasks: BackgroundTasks, request: Request) -> dict:
    if request.state.account:
        raise HTTPException(409, "请在授权的隔离环境按评测门禁执行开发基线")
    try:
        m1_candidate_audit.admitted()
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if m1_candidate_audit.baseline_status().get("state") == "running":
        return {"state": "running"}
    background_tasks.add_task(m1_candidate_audit.run_baseline)
    return {"state": "scheduled"}


@router.post("/api/evaluation/simple/{question_id}/decisions", status_code=201)
def save_simple_review(question_id: str, body: SimpleReviewUpdate, background_tasks: BackgroundTasks,
                       request: Request) -> dict:
    user = request.state.account
    try:
        event = m1_candidate_audit.review(question_id, body.decision, user.label if user else body.actor,
                                          "认证审核页面" if user else "本地审核页面",
                                          body.note or "已在页面核对问题、参考答案、官方来源及原文", body.version)
    except (OSError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc

    result = {"event": event, "state": None, "report": None, "export": None, "warning": None}
    try:
        state = m1_candidate_audit.review_items()
        result["state"] = state
        if state["approved"] == 50:
            if not user and m1_candidate_audit.baseline_status()["state"] == "waiting_for_review":
                background_tasks.add_task(m1_candidate_audit.run_baseline)
            result["export"] = str(m1_candidate_audit.export_reviewed())
        result["report"] = str(m1_candidate_audit.write_simple_report(state))
    except (OSError, ValueError):
        result["warning"] = "决定已保存，进度或报告暂未更新。可刷新页面或重新下载报告。"
    return result


@router.get("/api/pilot/questions")
def pilot_questions() -> dict:
    return pilot_review.list_questions()


@router.get("/api/pilot/questions/{question_id}/history")
def pilot_question_history(question_id: str) -> list[dict]:
    return pilot_review.review_history(question_id)


@router.post("/api/pilot/questions/{question_id}/reviews", status_code=201)
def pilot_question_review(question_id: str, body: PilotReviewUpdate, request: Request) -> dict:
    user = request.state.account
    if user and body.role != user.review_role:
        raise HTTPException(403, "Review role does not match signed-in account")
    return pilot_review.submit(question_id, body.question_version, body.role, body.decision,
                               user.label if user else body.actor, body.reason, body.verified,
                               account_id=str(user.id) if user else None)


@router.get("/api/evaluation/questions")
def review_questions() -> list[dict]:
    return review_queue.list_questions()


@router.get("/api/evaluation/questions/{question_id}/retrieval")
def review_retrieval(question_id: str, base_id: int) -> dict:
    return review_queue.retrieval_check(question_id, base_id)


@router.patch("/api/evaluation/questions/{question_id}")
def update_review(question_id: str, body: ReviewUpdate, request: Request) -> dict:
    if request.state.account:
        raise HTTPException(403, "Use the authenticated review workflow")
    return review_queue.save_review(question_id, body.status, body.reviewer, body.notes, body.verified)


@router.get("/api/knowledge-bases")
def list_bases(request: Request) -> list[dict]:
    user = request.state.account
    return knowledge.list_bases(user.id if user else None)


@router.post("/api/knowledge-bases", status_code=201)
def create_base(body: BaseCreate, request: Request) -> dict:
    user = request.state.account
    return knowledge.create_base(body.name, user.id if user else None)


@router.get("/api/knowledge-bases/{base_id}/documents")
def list_documents(base_id: int) -> list[dict]:
    return knowledge.list_documents(base_id)


@router.post("/api/knowledge-bases/{base_id}/documents", status_code=201)
async def upload_document(base_id: int, file: UploadFile = File(...), source_url: str | None = Form(None),
                          product: str | None = Form(None), product_version: str | None = Form(None)) -> dict:
    data = await file.read(knowledge.get_settings().max_upload_bytes + 1)
    return knowledge.ingest(base_id, file.filename or "", data, source_url, product, product_version)


@router.get("/api/documents/{document_id}")
def document_detail(document_id: str) -> dict:
    with knowledge.SessionLocal() as session:
        doc = session.get(knowledge.Document, document_id)
        if doc is None:
            raise HTTPException(404, "Document not found")
        return knowledge.document_dict(doc)


@router.get("/api/documents/{document_id}/file")
def original_file(document_id: str) -> FileResponse:
    doc = knowledge.get_document(document_id)
    return FileResponse(doc.stored_path, filename=doc.filename, content_disposition_type="attachment")


@router.get("/api/documents/{document_id}/text")
def document_text(document_id: str, page: int | None = None) -> dict:
    return knowledge.source_text(document_id, page)


@router.post("/api/documents/{document_id}/retry")
def retry_document(document_id: str) -> dict:
    return knowledge.retry_document(document_id)


@router.post("/api/knowledge-bases/{base_id}/search")
def search(base_id: int, body: Query) -> list[dict]:
    return knowledge.search(base_id, body.question)


@router.post("/api/knowledge-bases/{base_id}/retrieval-comparison")
def compare_retrieval(base_id: int, body: CompareQuery) -> dict:
    question = body.question.strip()
    if len(question) < 2:
        raise HTTPException(422, "请输入至少两个字符")
    return retrieval_lab.compare(base_id, question, body.top_k, product=(body.product or "").strip() or None,
                                 product_version=(body.product_version or "").strip() or None,
                                 cross_encoder=body.cross_encoder, include_candidates=body.include_candidates)


@router.post("/api/knowledge-bases/{base_id}/query-rewrite-comparison")
def compare_rewritten_query(base_id: int, body: RewriteComparisonQuery) -> dict:
    question = body.question.strip()
    if len(question) < 2:
        raise HTTPException(422, "请输入至少两个字符")
    subjects = ()
    if body.case_id is not None and body.strategy != "original":
        with SessionLocal() as session:
            case = session.get(diagnosis_cases.DiagnosisCase, str(body.case_id))
            if case is None or case.base_id != base_id:
                raise HTTPException(404, "诊断案例不存在")
            subjects = tuple(query_rewrite.from_report(diagnosis_cases.latest_run(session, case.id).report))
    return query_retrieval.compare(base_id, question, body.top_k, strategy=body.strategy,
                                   product=(body.product or "").strip() or None,
                                   product_version=(body.product_version or "").strip() or None,
                                   cross_encoder=body.cross_encoder, subjects=subjects)


@router.get("/api/knowledge-bases/{base_id}/parent-child-profiles")
def parent_child_profiles(base_id: int) -> list[dict]:
    return parent_child_index.list_profiles(base_id)


@router.post("/api/knowledge-bases/{base_id}/parent-child-comparison")
def compare_parent_child(base_id: int, body: ParentChildComparisonQuery) -> dict:
    question = body.question.strip()
    if len(question) < 2:
        raise HTTPException(422, "请输入至少两个字符")
    return parent_child_retrieval.compare(
        base_id, body.profile_id, question, body.top_k,
        product=(body.product or "").strip() or None, product_version=(body.product_version or "").strip() or None,
        cross_encoder=body.cross_encoder, rerank_heading=body.rerank_heading, include_candidates=body.include_candidates,
    )


@router.post("/api/knowledge-bases/{base_id}/packed-answer")
def answer_with_pack(base_id: int, body: PackedAnswerQuery) -> dict:
    question = body.question.strip()
    if len(question) < 2:
        raise HTTPException(422, "请输入至少两个字符")
    context = None
    if body.session_id:
        context = conversation_summary.inspect(diagnosis_session.get(base_id, body.session_id))
        if context["status"] in {"disabled", "expired"}:
            raise HTTPException(409, "该会话的历史上下文不可用")
    retrieval = packed_answer.retrieve(base_id, body.profile_id, question, body.top_k,
                                       rewrite=body.rewrite, product=(body.product or "").strip() or None,
                                       product_version=(body.product_version or "").strip() or None,
                                       cross_encoder=body.cross_encoder, rerank_heading=body.rerank_heading,
                                       conversation=context)
    result = packed_answer.generate(retrieval, body.mode, evidence_packing.Budget(evidence=body.evidence_tokens),
                                    conversation=context)
    return {**result, "retrieval": retrieval,
            "total_elapsed_ms": round(retrieval["total_elapsed_ms"] + result["elapsed_ms"], 2)}


@router.get("/api/knowledge-bases/{base_id}/retrieval-facets")
def retrieval_facets(base_id: int) -> list[dict]:
    return retrieval_lab.facets(base_id)


class AdvancedAnswerQuery(Query):
    profile_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    session_id: UUID | None = None
    rewrite: bool = True
    rerank: bool = True
    windows: bool = False


@router.post("/api/knowledge-bases/{base_id}/advanced-answer")
def answer_advanced(base_id: int, body: AdvancedAnswerQuery) -> dict:
    question = body.question.strip()
    if len(question) < 2:
        raise HTTPException(422, "请输入至少两个字符")
    context = (conversation_summary.inspect(diagnosis_session.get(base_id, body.session_id))
               if body.session_id else None)
    if context and context["status"] in {"disabled", "expired"}:
        raise HTTPException(409, "该会话的历史上下文不可用")
    return advanced_rag.answer(base_id, body.profile_id, question, rewrite=body.rewrite,
                               rerank=body.rerank, windows=body.windows, conversation=context)


@router.post("/api/knowledge-bases/{base_id}/answer")
def answer(base_id: int, body: Query) -> dict:
    return knowledge.answer(base_id, body.question)


@router.post("/api/knowledge-bases/{base_id}/diagnosis")
def diagnose(base_id: int, body: DiagnosisRequest) -> dict:
    if len(body.observation.strip()) < 2:
        raise HTTPException(422, "请输入故障现象或日志片段")
    return diagnosis.diagnose(base_id, body.observation)


@router.get("/api/diagnosis-agent/graph")
def diagnosis_agent_graph() -> dict:
    return {"mermaid": diagnosis_agent.describe_graph()}


@router.post("/api/knowledge-bases/{base_id}/diagnosis-agent")
def run_diagnosis_agent(base_id: int, body: DiagnosisAgentRequest) -> dict:
    if len(body.observation.strip()) < 2:
        raise HTTPException(422, "请输入故障现象或日志片段")
    return diagnosis_agent.run(base_id, body.observation, body.case_id)


@router.post("/api/knowledge-bases/{base_id}/agent-runs", status_code=201)
def create_agent_run(base_id: int, body: DiagnosisAgentRequest) -> dict:
    if len(body.observation.strip()) < 2:
        raise HTTPException(422, "请输入故障现象或日志片段")
    return agent_harness.create(base_id, body.observation, body.case_id)


@router.get("/api/knowledge-bases/{base_id}/agent-runs/{run_id}")
def get_agent_run(base_id: int, run_id: UUID) -> dict:
    return agent_harness.get(base_id, run_id)


@router.post("/api/knowledge-bases/{base_id}/agent-runs/{run_id}/pause")
def pause_agent_run(base_id: int, run_id: UUID, body: AgentRunVersion) -> dict:
    return agent_harness.pause(base_id, run_id, body.version)


@router.post("/api/knowledge-bases/{base_id}/agent-runs/{run_id}/resume")
def resume_agent_run(base_id: int, run_id: UUID, body: AdvanceAgentRun) -> dict:
    return agent_harness.advance(base_id, run_id, body.version, body.one_step)


@router.post("/api/knowledge-bases/{base_id}/agent-runs/{run_id}/cancel")
def cancel_agent_run(base_id: int, run_id: UUID, body: AgentRunVersion) -> dict:
    return agent_harness.cancel(base_id, run_id, body.version)


class HumanDiagnosisInput(BaseModel):
    request_id: UUID
    kind: Literal["log", "output", "affirmative", "counter", "skip", "unavailable"]
    text: str | None = Field(default=None, max_length=4000)


class InteractiveDiagnosisRequest(DiagnosisAgentRequest):
    advanced_profile_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    retain_conversation: bool = False
    incident_scope: incident_memory.Scope | None = None


def with_conversation(view: dict, *, refresh: bool = False) -> dict:
    if view.get("conversation_enabled"):
        try:
            view["conversation"] = conversation_summary.inspect(view, refresh=refresh)
        except PostgresError:
            view["conversation_error"] = "summary_storage_unavailable"
    return view


@router.post("/api/knowledge-bases/{base_id}/diagnosis-sessions", status_code=201)
def create_diagnosis_session(base_id: int, body: InteractiveDiagnosisRequest) -> dict:
    if len(body.observation.strip()) < 2:
        raise HTTPException(422, "请输入故障现象或脱敏日志")
    return diagnosis_session.create(base_id, body.observation, body.case_id,
                                    body.incident_scope.model_dump() if body.incident_scope else None,
                                    retain_conversation=body.retain_conversation, advanced_profile_id=body.advanced_profile_id)


@router.get("/api/knowledge-bases/{base_id}/diagnosis-sessions/{session_id}")
def read_diagnosis_session(base_id: int, session_id: UUID) -> dict:
    return with_conversation(diagnosis_session.get(base_id, session_id))


@router.post("/api/knowledge-bases/{base_id}/diagnosis-sessions/{session_id}/resume")
def recover_diagnosis_session(base_id: int, session_id: UUID) -> dict:
    return with_conversation(diagnosis_session.continue_pending(base_id, session_id), refresh=True)


@router.post("/api/knowledge-bases/{base_id}/diagnosis-sessions/{session_id}/checks/{check_id}")
def submit_diagnosis_observation(base_id: int, session_id: UUID, check_id: UUID, body: HumanDiagnosisInput) -> dict:
    text = body.text
    if body.kind in {"skip", "unavailable"}:
        if text:
            raise HTTPException(422, "跳过或无法获取时无需提交文本")
        text = None
    elif not text or not text.strip():
        raise HTTPException(422, "请输入实际观察或脱敏输出")
    return with_conversation(diagnosis_session.submit(base_id, session_id, check_id, body.request_id, body.kind, text), refresh=True)


@router.post("/api/knowledge-bases/{base_id}/diagnosis-sessions/{session_id}/close/{action}")
def close_diagnosis_session(base_id: int, session_id: UUID, action: Literal["finish", "cancel"]) -> dict:
    return with_conversation(diagnosis_session.close(base_id, session_id, action))


@router.get("/api/knowledge-bases/{base_id}/diagnosis-sessions/{session_id}/trace")
def diagnosis_session_trace(base_id: int, session_id: UUID) -> dict:
    trace = diagnosis_session.trace(base_id, session_id)
    if trace.get("conversation_enabled"):
        context = conversation_summary.inspect(diagnosis_session.get(base_id, session_id))
        trace["conversation"] = {key: value for key, value in context.items() if key not in {"recent", "history"}}
    return trace


class ConversationQuestion(Query):
    mode: Literal["none", "recent", "summary"] = "summary"


@router.post("/api/knowledge-bases/{base_id}/diagnosis-sessions/{session_id}/context-rewrite")
def rewrite_with_conversation(base_id: int, session_id: UUID, body: ConversationQuestion) -> dict:
    context = conversation_summary.inspect(diagnosis_session.get(base_id, session_id))
    return conversation_summary.rewrite_question(body.question.strip(), context, body.mode)


@router.get("/api/knowledge-bases/{base_id}/incidents")
def read_incidents(base_id: int) -> list[dict]:
    return incident_memory.list_incidents(base_id)


@router.post("/api/knowledge-bases/{base_id}/incidents", status_code=201)
def archive_incident(base_id: int, body: incident_memory.Archive, request: Request) -> dict:
    if user := request.state.account:
        body = body.model_copy(update={"confirmed_by": user.label})
    return incident_memory.archive(base_id, body, account_id=user.id if user else None)


@router.get("/api/knowledge-bases/{base_id}/incidents/{incident_id}")
def read_incident_versions(base_id: int, incident_id: UUID) -> list[dict]:
    return incident_memory.versions(base_id, incident_id)


@router.post("/api/knowledge-bases/{base_id}/incidents/{incident_id}/versions")
def revise_incident(base_id: int, incident_id: UUID, body: incident_memory.Archive, request: Request) -> dict:
    if user := request.state.account:
        body = body.model_copy(update={"confirmed_by": user.label})
    return incident_memory.archive(base_id, body, incident_id, account_id=user.id if user else None)


@router.post("/api/knowledge-bases/{base_id}/incidents/{incident_id}/revoke")
def revoke_incident(base_id: int, incident_id: UUID, body: incident_memory.Revoke, request: Request) -> dict:
    if user := request.state.account:
        body = body.model_copy(update={"actor": user.label})
    return incident_memory.revoke(base_id, incident_id, body, account_id=user.id if user else None)


@router.post("/api/knowledge-bases/{base_id}/incidents/{incident_id}/versions/{version}/index")
def retry_incident_index(base_id: int, incident_id: UUID, version: int) -> dict:
    return incident_memory.index_version(base_id, incident_id, version)


@router.get("/api/diagnosis-cases")
def list_diagnosis_cases(request: Request) -> list[dict]:
    user = request.state.account
    return diagnosis_cases.list_cases(user.id if user else None)


@router.get("/api/diagnosis-cases/{case_id}")
def get_diagnosis_case(case_id: str) -> dict:
    return diagnosis_cases.get_case(case_id)


@router.post("/api/knowledge-bases/{base_id}/diagnosis-cases", status_code=201)
def create_diagnosis_case(base_id: int, body: DiagnosisCaseRequest) -> dict:
    if len(body.observation.strip()) < 2:
        raise HTTPException(422, "请输入故障现象或日志片段")
    return diagnosis_cases.add_case(base_id, body.title, body.observation)


@router.post("/api/diagnosis-cases/{case_id}/runs", status_code=201)
def append_diagnosis_followup(case_id: str, body: DiagnosisFollowupRequest) -> dict:
    if len(body.observation.strip()) < 2:
        raise HTTPException(422, "请输入补充的故障现象或日志片段")
    return diagnosis_cases.add_followup(case_id, body.expected_revision, body.observation)
