"use client";

import { FormEvent, useEffect, useState } from "react";

import { InteractiveDiagnosis, rememberSession, sessionPath, type Session } from "./interactive-diagnosis";
import { IncidentExperience, IncidentWorkspace, ScopeFields, type Incident, type Scope } from "./incident-memory";

const api = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
const defaultIncidentScope: Scope = { product: "Kubernetes", product_version: null, environment: null };
type Base = { id: number; name: string };
export type Subject = { type: string; name: string | null; namespace: string | null };
type ObservationState = { subject: Subject; predicate: string; status: "ACTIVE" | "INACTIVE" | "CONFLICTED";
  turn_id: number; line: number; observation_ids: string[] };
type Observation = { observation_id: string; subject: Subject; predicate: string;
  polarity: string; reason: string; turn_id: number; source_text: string | null;
  source_span: { start: number | null; end: number | null; line: number } };
type Hypothesis = { symptom: string; text: string; next_check: string; evidence_number: number | null;
  supports?: { subject: Subject; observation_ids: string[] }[] };
type CaseEvidence = {
  relation: string; description: string; source_text: string; turn_id: number; line: number; start: number;
};
type Assessment = Hypothesis & { candidate_id?: string; status: string; case_evidence: CaseEvidence[];
  historical_case_evidence?: CaseEvidence[] };
export type Report = {
  observed_signals: { symptom: string; line: number; observed_in?: number }[];
  hypotheses: Hypothesis[];
  candidate_assessments?: Assessment[];
  evidence: { number: number; filename: string; excerpt: string; source_url: string | null }[];
  without_evidence: string[];
  follow_up?: { symptom: string | null; request: string }[];
  observations?: Observation[];
  observation_states?: ObservationState[];
  observation_changes?: (ObservationState & { from_status: ObservationState["status"] | null })[];
  pending_observations?: Observation[];
  incident_experience?: Incident[];
};

function subjectName(subject: Subject) {
  if (subject.type === "ambiguous") return subject.name ? `Pod ${subject.name}（作用域待确认）` : "主体待确认";
  if (!subject.name) return "未指定主体";
  return subject.namespace ? `Pod ${subject.namespace}/${subject.name}` : `Pod ${subject.name}（未注明 Namespace）`;
}

const stateLabel = { ACTIVE: "活动", INACTIVE: "已否定", CONFLICTED: "观察冲突" };
const assessmentLabel: Record<string, string> = {
  case_supported: "有现场支持", background: "一般排查线索", competing: "有其他现场解释",
  conflicted: "现场证据冲突", contradicted: "有现场反证",
};
const evidenceLabel: Record<string, string> = { support: "支持", counter: "反证", alternative: "其他解释" };
const reasonLabel: Record<string, string> = {
  question: "疑问", speculation: "推测", historical: "历史描述",
  unresolved: "待核查", ambiguous_subject: "主体歧义",
};
type CaseSummary = { id: string; title: string; base_id: number; updated_at: string };
type DiagnosisCase = CaseSummary & {
  runs: { revision: number; created_at: string; report: Report }[];
};

type AgentResult = {
  run_id: string; turn_id: number; knowledge_base_id: number; diagnosis_report: Report | null;
  termination_reason: string | null; status: string; version: number; recovery_count: number;
  checkpoint_id: string | null; next_node: string | null; pause_requested: boolean; cancel_requested: boolean;
  retries: number; chat_calls: number;
  model_token_usage: {
    reported_input: number; reported_output: number; unknown_attempts: number;
    charged_input: number; charged_output: number; remaining_input: number; remaining_output: number;
  };
  physical_attempts: { logical_tool_call_id: string; physical_attempt_number: number;
    metadata: { tool_name: string; error_category?: string | null; retry_decision?: string;
      retry_delay_ms?: number; phase: string } }[];
  reused_results: number; lifecycle: { status: string; reason: string; at: string; attempt_id: string | null }[];
  steps: number; tools: number; retrievals: number; budget: {
    max_steps: number; max_tools: number; max_retrievals: number; timeout_seconds: number;
  };
  remaining_budget: { seconds: number; tools: number; retrievals: number; steps: number };
  trace: { execution_order: number; kind: "node" | "tool" | "model"; node_name: string; tool_name?: string;
    elapsed_ms: number; route_reason?: string; error_type?: string | null; execution?: string }[];
};

const agentStatuses: Record<string, string> = {
  CREATED: "待执行", RUNNING: "执行中", INTERRUPTED: "已暂停", RECOVERABLE: "可恢复",
  COMPLETED: "已完成", FAILED: "执行失败", CANCELLED: "已取消",
};

function agentPath(base: string | number, runId?: string) {
  return `/api/knowledge-bases/${base}/agent-runs${runId ? `/${runId}` : ""}`;
}

function rememberAgent(run: AgentResult | null) {
  const url = new URL(window.location.href);
  if (run) {
    url.searchParams.set("agentRun", run.run_id);
    url.searchParams.set("base", String(run.knowledge_base_id));
  } else {
    url.searchParams.delete("agentRun");
    url.searchParams.delete("base");
  }
  window.history.replaceState(null, "", url);
}

const agentReasons: Record<string, string> = {
  evidence_sufficient: "已取得可核验的资料",
  missing_information: "现有证据不足，需要补充信息",
  case_evidence_requires_review: "现场证据需要人工核查",
  observation_unavailable: "无法分析提供的观察",
  retrieval_unavailable: "未能检索或核验相关资料",
  step_budget: "已达到步骤上限", retrieval_budget: "已达到检索次数上限",
  tool_budget: "已达到工具调用上限", time_budget: "已达到时间上限",
  cancelled: "已停止后续工具调用", tool_retry_limit: "已达到工具重试上限",
  tool_timeout_unconfirmed: "工具超时，尚无法确认上游已停止",
};

function exportAgentTrace(run: AgentResult) {
  const { diagnosis_report: _report, ...trace } = run;
  const url = URL.createObjectURL(new Blob([JSON.stringify(trace, null, 2)], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `devflow-agent-${run.run_id}.json`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function request<T>(path: string, body?: object): Promise<T> {
  const response = await fetch(api + path, body ? {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  } : { cache: "no-store" });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "诊断服务暂不可用");
  return data;
}

export default function DiagnosisPage() {
  const [bases, setBases] = useState<Base[]>([]);
  const [baseId, setBaseId] = useState("");
  const [observation, setObservation] = useState("");
  const [preview, setPreview] = useState<Report | null>(null);
  const [agentMode, setAgentMode] = useState(false);
  const [advancedProfiles, setAdvancedProfiles] = useState<{id: string; name: string; config: {documents: string[]}}[]>([]);
  const [advancedProfile, setAdvancedProfile] = useState("");
  const [retainConversation, setRetainConversation] = useState(false);
  const [interactiveMode, setInteractiveMode] = useState(false);
  const [useIncidents, setUseIncidents] = useState(false);
  const [incidentScope, setIncidentScope] = useState<Scope>(defaultIncidentScope);
  const [session, setSession] = useState<Session | null>(null);
  const [sessionReportPhase, setSessionReportPhase] = useState<number | null>(null);
  const [runFirstStepOnly, setRunFirstStepOnly] = useState(false);
  const [agent, setAgent] = useState<AgentResult | null>(null);
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [activeCase, setActiveCase] = useState<DiagnosisCase | null>(null);
  const [viewRevision, setViewRevision] = useState(1);
  const [title, setTitle] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const url = new URL(window.location.href);
    const runId = url.searchParams.get("agentRun");
    const sessionId = url.searchParams.get("session");
    const caseId = url.searchParams.get("case");
    const restoreBase = url.searchParams.get("base");
    if (sessionId && restoreBase && /^[0-9]+$/.test(restoreBase) && /^[0-9a-f-]{36}$/i.test(sessionId)) {
      setInteractiveMode(true);
      setBaseId(restoreBase);
      request<Session>(sessionPath(restoreBase, sessionId)).then((restored) => {
        setSession(restored);
        setSessionReportPhase(Number(url.searchParams.get("phase")) || null);
        if (restored.incident_scope) {
          setUseIncidents(true);
          setIncidentScope(restored.incident_scope);
        }
      })
        .catch((cause: Error) => setError(cause.message));
    } else if (caseId && /^[0-9a-f-]{36}$/i.test(caseId)) {
      request<DiagnosisCase>(`/api/diagnosis-cases/${caseId}`).then((item) => {
        setActiveCase(item);
        setBaseId(String(item.base_id));
        setViewRevision(Number(url.searchParams.get("revision")) || item.runs[0].revision);
      }).catch((cause: Error) => setError(cause.message));
    } else if (runId && restoreBase && /^[0-9]+$/.test(restoreBase) && /^[0-9a-f-]{36}$/i.test(runId)) {
      setAgentMode(true);
      setBaseId(restoreBase);
      request<AgentResult>(agentPath(restoreBase, runId)).then(setAgent)
        .catch((cause: Error) => setError(cause.message));
    }
    request<Base[]>("/api/knowledge-bases")
      .then((rows) => {
        setBases(rows);
        if (rows[0]) setBaseId((current) => current || String(rows[0].id));
      })
      .catch(() => setError("无法加载知识库，请确认本地服务已启动。"));
    request<CaseSummary[]>("/api/diagnosis-cases")
      .then(setCases).catch(() => setError("无法读取案例历史，请确认数据库已升级。"));
  }, []);

  const currentRunId = agent?.run_id;
  const currentRunBase = agent?.knowledge_base_id;
  const runStatus = agent?.status;
  useEffect(() => {
    if (!currentRunId || currentRunBase === undefined || (!busy && runStatus !== "RUNNING")) return;
    let active = true;
    const interval = window.setInterval(() => {
      request<AgentResult>(agentPath(currentRunBase, currentRunId)).then((update) => {
        if (active) setAgent((current) => current?.run_id === update.run_id && update.version >= current.version ? update : current);
      }).catch(() => {});
    }, 500);
    return () => { active = false; window.clearInterval(interval); };
  }, [busy, currentRunId, currentRunBase, runStatus]);

  function clearAgent() {
    setAgent(null);
    rememberAgent(null);
    setSession(null);
    setSessionReportPhase(null);
    rememberSession(null);
  }

  async function refreshRun(run: AgentResult) {
    setError("");
    try { setAgent(await request<AgentResult>(agentPath(run.knowledge_base_id, run.run_id))); }
    catch (cause) { setError((cause as Error).message); }
  }

  async function updateRun(run: AgentResult, action: "resume" | "pause" | "cancel", oneStep = false) {
    setAgent(await request<AgentResult>(`${agentPath(run.knowledge_base_id, run.run_id)}/${action}`,
      action === "resume" ? { version: run.version, one_step: oneStep } : { version: run.version }));
  }

  async function controlRun(run: AgentResult, action: "resume" | "pause" | "cancel") {
    if (action === "resume") setBusy(true);
    setError("");
    try { await updateRun(run, action); }
    catch (cause) {
      const message = (cause as Error).message;
      await refreshRun(run);
      setError(message);
    } finally {
      if (action === "resume") setBusy(false);
    }
  }

  const shownSessionReport = session?.reports.find((item) => item.phase === sessionReportPhase) ?? session?.reports.at(-1);
  const report = session ? shownSessionReport?.report : agent ? agent.diagnosis_report :
    (activeCase ? activeCase.runs.find((run) => run.revision === viewRevision)?.report : preview);
  const validInput = !busy && runStatus !== "RUNNING" && !!baseId && observation.trim().length >= 2;

  function showCase(item: DiagnosisCase, keepObservation = false) {
    setActiveCase(item);
    setViewRevision(item.runs[0].revision);
    setBaseId(String(item.base_id));
    if (!keepObservation) setObservation("");
    setPreview(null);
    clearAgent();
    const { id, title, base_id, updated_at } = item;
    setCases((rows) => [{ id, title, base_id, updated_at }, ...rows.filter((row) => row.id !== id)].slice(0, 50));
  }

  async function openCase(id: string, keepObservation = false) {
    setBusy(true);
    setError("");
    try {
      showCase(await request<DiagnosisCase>(`/api/diagnosis-cases/${id}`), keepObservation);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (!interactiveMode || !baseId) return;
    let cancelled = false;
    setAdvancedProfile(""); setAdvancedProfiles([]);
    request<typeof advancedProfiles>(`/api/knowledge-bases/${baseId}/parent-child-profiles`)
      .then(rows => { if (!cancelled) setAdvancedProfiles(rows.filter(row => !row.config.documents.length)); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [interactiveMode, baseId]);

  async function run(save: boolean) {
    setBusy(true);
    setError("");
    try {
      if (interactiveMode && !save) {
        clearAgent();
        const created = await request<Session>(sessionPath(baseId), { observation, case_id: activeCase?.id ?? null,
          retain_conversation: retainConversation, advanced_profile_id: advancedProfile || null, ...(useIncidents ? { incident_scope: incidentScope } : {}) });
        setSession(created);
        setSessionReportPhase(null);
        rememberSession(created);
        setSession(await request<Session>(sessionPath(baseId, created.diagnosis_session_id) + "/resume", {}));
      } else if (agentMode && !save) {
        clearAgent();
        const created = await request<AgentResult>(agentPath(baseId), { observation, case_id: activeCase?.id ?? null });
        setAgent(created);
        rememberAgent(created);
        await updateRun(created, "resume", runFirstStepOnly);
      } else if (activeCase) {
        showCase(await request<DiagnosisCase>(`/api/diagnosis-cases/${activeCase.id}/runs`, {
          observation, expected_revision: activeCase.runs[0].revision,
        }));
      } else if (save) {
        showCase(await request<DiagnosisCase>(`/api/knowledge-bases/${baseId}/diagnosis-cases`, { title, observation }));
      } else {
        setPreview(await request<Report>(`/api/knowledge-bases/${baseId}/diagnosis`, { observation }));
      }
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (validInput) void run(false);
  }

  return <main className="workspace">
    <header className="workspace-header"><a href="/">← DevFlow RAG</a><a href="/playground">检索实验室</a></header>
    <div className="workspace-intro"><h1>故障诊断</h1><p>从日志中定位故障信号，再用知识库找可核对的排查证据。</p></div>
    <section className="panel retrieval-lab-form">
      <label>案例<select value={activeCase?.id ?? ""} disabled={busy} onChange={(event) => {
        if (event.target.value) void openCase(event.target.value);
        else { setActiveCase(null); setObservation(""); setTitle(""); setPreview(null); clearAgent(); }
      }}>
        <option value="">新诊断</option>
        {cases.map((item) => <option value={item.id} key={item.id}>{item.title} · {new Date(item.updated_at).toLocaleString()}</option>)}
      </select></label>
      {activeCase && <label>报告版本<select value={viewRevision} disabled={busy} onChange={(event) => {
        setViewRevision(Number(event.target.value)); clearAgent();
      }}>
        {activeCase.runs.map((item) => <option value={item.revision} key={item.revision}>第 {item.revision} 次 · {new Date(item.created_at).toLocaleString()}</option>)}
      </select></label>}
      {activeCase && <button type="button" disabled={busy} onClick={() => void openCase(activeCase.id, true)}>刷新案例历史</button>}
    </section>
    <form className="panel retrieval-lab-form" onSubmit={submit}>
      <label>知识库<select value={baseId} disabled={busy || !!activeCase || !bases.length} onChange={(event) => {
        setBaseId(event.target.value); setPreview(null); clearAgent();
      }}>
        {!bases.length && <option value="">暂无可选知识库</option>}
        {bases.map((base) => <option key={base.id} value={base.id}>{base.name}</option>)}
      </select></label>
      <label>{activeCase ? "补充现象或脱敏日志" : "故障现象或脱敏日志"}<textarea value={observation} onChange={(event) => setObservation(event.target.value)}
        disabled={busy} maxLength={4000} placeholder="例如 Pod 状态显示 CrashLoopBackOff" /></label>
      <label>诊断模式<select value={interactiveMode ? "interactive" : agentMode ? "agent" : "traditional"} disabled={busy} onChange={(event) => {
        setAgentMode(event.target.value === "agent");
        setInteractiveMode(event.target.value === "interactive"); clearAgent(); setPreview(null);
      }}>
        <option value="traditional">传统诊断</option><option value="agent">LangGraph 实验模式</option>
        <option value="interactive">LangGraph 连续排查</option>
      </select></label>
      {interactiveMode ? <>
        <p className="hint">提交脱敏现象后，系统会根据当前证据邀请你补充核查结果。</p>
        <label><input type="checkbox" style={{ width: "auto" }} checked={useIncidents}
          onChange={(event) => setUseIncidents(event.target.checked)} disabled={busy} /> 查找历史已确认案例</label>
        <label><input type="checkbox" style={{ width: "auto" }} checked={retainConversation}
          onChange={(event) => setRetainConversation(event.target.checked)} disabled={busy} />
          保存脱敏原始消息并启用历史摘要</label>
        <label>诊断知识检索<select value={advancedProfile} disabled={busy} onChange={event => setAdvancedProfile(event.target.value)}>
          <option value="">默认 Dense</option>{advancedProfiles.map(row => <option key={row.id} value={row.id}>Advanced RAG · {row.name}</option>)}
        </select></label>
        {useIncidents && <fieldset disabled={busy}><legend>本次故障适用范围</legend>
          <ScopeFields scope={incidentScope} update={setIncidentScope} /></fieldset>}
      </> : agentMode ? <>
        <p className="hint">仅预览。暂停在检查点生效，暂停期间仍计入总时限。请只输入脱敏日志。</p>
        <label><input type="checkbox" style={{ width: "auto" }} checked={runFirstStepOnly} onChange={(event) => setRunFirstStepOnly(event.target.checked)}
          disabled={busy} /> 在首个检查点暂停</label>
      </> :
        activeCase ? <p className="hint">补充内容将用于最新报告。建议注明 Pod 和 Namespace，方便识别变化。</p> :
        <label>案例名称（保存时填写）<input value={title} onChange={(event) => setTitle(event.target.value)} disabled={busy} maxLength={120} /></label>}
      <div className="simple-actions">
        <button disabled={!validInput}>{busy ? "正在查找…" : interactiveMode ? "开始连续排查" : agentMode ? "运行 LangGraph 诊断" :
          activeCase ? "重新诊断并保存" : "查看诊断"}</button>
        {!activeCase && !agentMode && !interactiveMode && <button type="button" disabled={!validInput || !title.trim()} onClick={() => void run(true)}>诊断并保存案例</button>}
      </div>
      <p className="hint">案例保留信号、诊断结果和引文，不保存输入的原始日志。</p>
    </form>
    {error && <p className="notice error" role="alert">{error}</p>}
    {session && <InteractiveDiagnosis key={session.diagnosis_session_id} session={session} request={request}
      onUpdate={(next) => { setSession(next); setSessionReportPhase(null); }} reportPhase={sessionReportPhase} onSelect={setSessionReportPhase} />}
    {report && <IncidentExperience rows={report.incident_experience ?? []}
      statuses={session?.incident_statuses ?? {}} shown={!!session?.incident_scope} />}
    {baseId && (interactiveMode || activeCase) && <IncidentWorkspace
      key={`${baseId}:${session?.diagnosis_session_id ?? activeCase?.id}:${session ? shownSessionReport?.phase : viewRevision}`}
      base={baseId} report={report ?? undefined}
      source={session && shownSessionReport ? { session_id: session.diagnosis_session_id, report_version: shownSessionReport.phase }
        : activeCase && !agent && !session && report ? { case_id: activeCase.id, report_version: viewRevision } : undefined}
      defaults={session?.incident_scope ?? defaultIncidentScope} request={request}
      onChange={() => { if (session) void request<Session>(sessionPath(baseId, session.diagnosis_session_id))
        .then((next) => setSession((current) => current?.diagnosis_session_id === next.diagnosis_session_id ? next : current))
        .catch((cause: Error) => setError(cause.message)); }} />}
    {agent && <section className="panel" aria-label="LangGraph 执行记录">
      <h2>LangGraph 执行记录</h2>
      <p role="status">{agentStatuses[agent.status]}{agent.cancel_requested && agent.status === "RUNNING" ? " · 已请求取消，等待当前工具退出" :
        agent.pause_requested ? " · 将在检查点暂停" : ""}</p>
      {agent.termination_reason && <p>{agentReasons[agent.termination_reason] ?? agent.termination_reason}</p>}
      <p className="hint"><code>{agent.run_id}</code> · 恢复 {agent.recovery_count} 次 · 复用 {agent.reused_results} 次</p>
      <p className="hint">检查点 {agent.checkpoint_id ?? "尚未写入"}{agent.next_node && ` · 下一步 ${agent.next_node}`}</p>
      <div className="simple-actions">
        {["CREATED", "INTERRUPTED", "RECOVERABLE"].includes(agent.status) &&
          <button type="button" disabled={busy} onClick={() => void controlRun(agent, "resume")}>恢复运行</button>}
        {agent.status === "RUNNING" && <button type="button" disabled={agent.pause_requested || agent.cancel_requested}
          onClick={() => void controlRun(agent, "pause")}>请求暂停</button>}
        {["CREATED", "RUNNING", "INTERRUPTED", "RECOVERABLE"].includes(agent.status) &&
          <button type="button" disabled={agent.cancel_requested} onClick={() => void controlRun(agent, "cancel")}>取消运行</button>}
        <button type="button" onClick={() => void refreshRun(agent)}>刷新运行状态</button>
      </div>
      <p className="hint">步骤 {agent.steps}/{agent.budget.max_steps} · 工具 {agent.tools}/{agent.budget.max_tools}
        {" · "}检索 {agent.retrievals}/{agent.budget.max_retrievals} · 剩余约 {agent.remaining_budget.seconds.toFixed(1)} 秒</p>
      <p className="hint">剩余工具 {agent.remaining_budget.tools} 次 · 剩余检索 {agent.remaining_budget.retrievals} 次 · 重试 {agent.retries} 次</p>
      {agent.chat_calls > 0 && <p className="hint">
        模型返回用量 {agent.model_token_usage.reported_input} 输入 / {agent.model_token_usage.reported_output} 输出 Token
        {" · "}剩余 {agent.model_token_usage.remaining_input} 输入 / {agent.model_token_usage.remaining_output} 输出
        {agent.model_token_usage.unknown_attempts > 0 && ` · ${agent.model_token_usage.unknown_attempts} 次用量未知，按预留扣减`}
      </p>}
      {agent.physical_attempts.length > 0 && <details open><summary>工具尝试与异常</summary>
        <ol>{agent.physical_attempts.map((item) => <li key={`${item.logical_tool_call_id}:${item.physical_attempt_number}`}>
          {item.metadata.tool_name} · 第 {item.physical_attempt_number} 次
          {item.metadata.error_category && ` · ${item.metadata.error_category}`}
          {item.metadata.retry_decision === "retry" && ` · 计划重试（${item.metadata.retry_delay_ms} ms）`}
          {item.metadata.phase === "started" && " · 结果未提交"}
        </li>)}</ol>
      </details>}
      <ol>{agent.trace.map((item) => <li key={item.execution_order}>
        {item.tool_name ?? item.node_name} · {item.elapsed_ms} ms {item.error_type && `· ${item.error_type}`}{item.execution === "reused" && " · 复用"}
      </li>)}</ol>
      <details><summary>查看暂停与恢复历史</summary><ol>{agent.lifecycle.map((item, index) =>
        <li key={index}>{agentStatuses[item.status]} · {item.reason} · {new Date(item.at).toLocaleString()}</li>)}</ol></details>
      <button type="button" onClick={() => exportAgentTrace(agent)}>下载 LangGraph 执行记录</button>
    </section>}
    {report && <p className="hint" role="status">{session ? `会话报告 · 第 ${shownSessionReport?.turn_id} 轮` : agent ? `LangGraph 预览 · 第 ${agent.turn_id} 轮` : activeCase
      ? `${viewRevision === activeCase.runs[0].revision ? "当前报告" : "历史报告"} · 第 ${viewRevision} 次`
      : "本次预览"}</p>}
    {report && <div className="retrieval-lab-results" aria-live="polite">
      <section className="panel"><h2>当前活动故障信号</h2>
        {report.observation_states ? <>
          {report.observation_states.some((item) => item.status === "ACTIVE") ?
            <ul>{report.observation_states.filter((item) => item.status === "ACTIVE").map((item) =>
              <li key={item.observation_ids.join(",")}>{subjectName(item.subject)} · {item.predicate} · 第 {item.turn_id} 轮，第 {item.line} 行</li>)}</ul> :
            <p>当前没有活动信号。</p>}
          {report.observation_states.some((item) => item.status !== "ACTIVE") && <>
            <h3>已否定或有冲突的信号</h3><ul>{report.observation_states.filter((item) => item.status !== "ACTIVE").map((item) =>
              <li key={item.observation_ids.join(",")}>{subjectName(item.subject)} · {item.predicate} · {stateLabel[item.status]} · 第 {item.turn_id} 轮，第 {item.line} 行</li>
            )}</ul></>}
          {!!report.observation_changes?.length && <><h3>本轮状态变化</h3><ul>{report.observation_changes.map((item) =>
            <li key={item.observation_ids.join(",")}>{subjectName(item.subject)} · {item.predicate} · {item.from_status ? stateLabel[item.from_status] : "未记录"} → {stateLabel[item.status]}</li>
          )}</ul></>}
          {!!report.pending_observations?.length && <><h3>待核查</h3><ul>{report.pending_observations.map((item) =>
            <li key={item.observation_id}>{subjectName(item.subject)} · {item.predicate} · {reasonLabel[item.reason] ?? "未确定"} · 第 {item.turn_id} 轮，第 {item.source_span.line} 行</li>
          )}</ul></>}
          {!!report.observations?.length && <details><summary>查看本轮输入依据</summary><ul>{report.observations.map((item) =>
            <li key={item.observation_id}>{subjectName(item.subject)} · {item.source_text} · 第 {item.source_span.line} 行，字符 {item.source_span.start}–{item.source_span.end}</li>
          )}</ul></details>}
        </> : report.observed_signals.length ? <ul>{report.observed_signals.map((signal) =>
          <li key={signal.symptom}>{signal.symptom} · {signal.observed_in ? `第 ${signal.observed_in} 次输入，` : ""}第 {signal.line} 行</li>)}</ul> :
          <p>没有匹配已支持的故障信号。</p>}
        <h2>候选原因和核查步骤</h2>
        {!report.hypotheses.length && <p>当前证据不足。可补充具体错误码、事件或组件状态。</p>}
        {report.candidate_assessments ? report.candidate_assessments.map((item) => <article key={`${item.candidate_id ?? item.symptom}:${item.supports?.[0].observation_ids.join(",")}`}>
          <h3>{item.symptom} · {assessmentLabel[item.status]}</h3>
          {!!item.supports?.length && <p className="hint">{subjectName(item.supports[0].subject)}</p>}
          <p>{item.text} {item.evidence_number !== null && <a href={`#evidence-${item.evidence_number}`}>[文档线索 {item.evidence_number}]</a>}</p>
          {!!item.case_evidence.length && <ul>{item.case_evidence.map((evidence) =>
            <li key={`${evidence.turn_id}:${evidence.start}:${evidence.relation}`}>
              {evidenceLabel[evidence.relation]}：{evidence.description} · 第 {evidence.turn_id} 轮，第 {evidence.line} 行 · {evidence.source_text}
            </li>)}</ul>}
          {!!item.historical_case_evidence?.length && <p className="hint">上次具体观察（待重新核查）：{item.historical_case_evidence.map((evidence) =>
            `第 ${evidence.turn_id} 轮 ${evidence.source_text}`).join("、")}</p>}
          {["case_supported", "background"].includes(item.status) && <p>{item.next_check}</p>}
        </article>) : report.hypotheses.map((item) => <article key={item.symptom}>
          <h3>{item.symptom}</h3><p>{item.text} <a href={`#evidence-${item.evidence_number}`}>[证据 {item.evidence_number}]</a></p>
          {!!item.supports?.length && <p className="hint">当前观察：{item.supports.map((link) => subjectName(link.subject)).join("、")}</p>}
          <p>{item.next_check}</p>
        </article>)}
        {report.without_evidence.length > 0 && <p>证据不足的信号：{report.without_evidence.join("、")}</p>}
        {!!report.follow_up?.length && <><h3>建议补充的信息</h3><ul>
          {report.follow_up.map((item) => <li key={item.symptom ?? "general"}>
            {item.symptom && <strong>{item.symptom} · </strong>}{item.request}
          </li>)}
        </ul></>}
      </section>
      <section className="panel"><h2>知识库原文</h2>
        {!!report.evidence.length && <p className="hint">文档提供一般排查依据。候选原因仍需结合现场观察确认。</p>}
        {!report.evidence.length && <p>暂无满足当前规则的证据。</p>}
        <ol>{report.evidence.map((item) => <li id={`evidence-${item.number}`} key={item.number}>
          <strong>{item.filename}</strong>
          <details><summary>查看原文片段</summary><blockquote>{item.excerpt}</blockquote></details>
          {item.source_url && /^https?:\/\//i.test(item.source_url) &&
            <a href={item.source_url} target="_blank" rel="noreferrer">打开来源 ↗</a>}
        </li>)}</ol>
      </section>
    </div>}
  </main>;
}
