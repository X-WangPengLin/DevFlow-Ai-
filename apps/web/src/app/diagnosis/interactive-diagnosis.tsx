"use client";

import { useRef, useState } from "react";
import type { Report, Subject } from "./page";
import type { Scope } from "./incident-memory";

type Conversation = {
  status: string; reason: string; trigger_threshold: number; before_estimate: number; after_estimate: number;
  budget: { context: number; output_reserve: number };
  recent: { phase: number; kind: string; text: string }[];
  history: { phase: number; kind: string; text: string }[];
  summary: { version: number; covered_start: number; covered_phase: number;
    entries: { id: string; phase: number; kind: string; predicate?: string; status?: string }[];
    usage: { input_tokens: number | null; output_tokens: number | null; elapsed_ms: number } } | null;
};
type ContextRewrite = { rewritten_query: string | null; fallback_reason: string | null; calls: number;
  input_tokens: number | null; output_tokens: number | null };

export type Session = {
  diagnosis_session_id: string;
  knowledge_base_id: number;
  status: "ACTIVE" | "WAITING" | "COMPLETED" | "FAILED" | "EXPIRED" | "CANCELLED";
  reason: string | null;
  expires_at: string;
  phase: number;
  max_phases: number;
  check: { check_id: string; subject: Subject; question: string; action: string;
    priority_reason: string; evidence_numbers: number[];
    historical_reference?: { incident_id: string; version: number } } | null;
  incident_scope?: Scope | null;
  conversation?: Conversation;
  advanced_profile_id?: string;
  conversation_error?: string;
  incident_statuses?: Record<string, string>;
  budget: { phases_reserved: number; per_phase: { timeout_seconds: number }; remaining: Record<string, number> };
  reports: { phase: number; turn_id: number; run_id: string; report: Report }[];
  decisions: { phase: number; kind: string; status: string }[];
};

export function sessionPath(base: string | number, session?: string) {
  return `/api/knowledge-bases/${base}/diagnosis-sessions${session ? `/${session}` : ""}`;
}

export function rememberSession(session: Session | null) {
  const url = new URL(window.location.href);
  if (session) {
    url.searchParams.delete("phase");
    url.searchParams.delete("case");
    url.searchParams.delete("revision");
    url.searchParams.set("session", session.diagnosis_session_id);
    url.searchParams.set("base", String(session.knowledge_base_id));
  } else {
    url.searchParams.delete("session");
    url.searchParams.delete("phase");
    if (!url.searchParams.has("agentRun")) url.searchParams.delete("base");
  }
  window.history.replaceState(null, "", url);
}

const statuses = { ACTIVE: "执行待继续", WAITING: "等待人工核查", COMPLETED: "排查已结束",
  FAILED: "本阶段执行失败", EXPIRED: "会话已过期", CANCELLED: "会话已取消" };
const reasons: Record<string, string> = { phase_budget_exhausted: "已达到排查阶段上限",
  current_report_ready: "当前报告已可指导人工复核", no_further_information: "当前没有可进一步核查的信息",
  user_finished: "已手动结束", user_cancelled: "已手动取消", session_expired: "已超过会话时限" };
const outcomes: Record<string, string> = { RECORDED: "已记录", UNRESOLVED: "内容仍待人工核查",
  SKIPPED: "已跳过", UNAVAILABLE: "无法取得", FAILED: "执行失败" };

type Request = <T>(path: string, body?: object) => Promise<T>;
type Trace = {
  checkpoints: { checkpoint_id: string; phase: number | null; next: string[]; wait_ids: string[] }[];
  runs: { run_id: string; turn_id: number; trace: { execution_order: number; node_name: string; tool_name?: string; tool_result_summary?: { retrieval?: {mode: string; effective_mode: string} } }[] }[];
};

export function InteractiveDiagnosis({ session, request, onUpdate, reportPhase, onSelect }: {
  session: Session; request: Request; onUpdate: (session: Session) => void; reportPhase: number | null;
  onSelect: (phase: number | null) => void;
}) {
  const [kind, setKind] = useState("output");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [rewriteQuestion, setRewriteQuestion] = useState("");
  const [rewriteResult, setRewriteResult] = useState<ContextRewrite | null>(null);
  const [trace, setTrace] = useState<Trace | null>(null);
  const pending = useRef<{ signature: string; id: string } | null>(null);
  const path = sessionPath(session.knowledge_base_id, session.diagnosis_session_id);
  const check = session.check;

  async function update(action: string, body?: object) {
    setBusy(true);
    setError("");
    try {
      onUpdate(await request<Session>(path + action, body));
      setText("");
      pending.current = null;
      setTrace(null);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function submit(action = kind) {
    if (!check) return;
    const content = ["skip", "unavailable"].includes(action) ? null : text;
    const signature = JSON.stringify([check.check_id, action, content]);
    if (pending.current?.signature !== signature) pending.current = { signature, id: crypto.randomUUID() };
    void update(`/checks/${check.check_id}`, { request_id: pending.current.id, kind: action, text: content });
  }

  async function showTrace(download: boolean) {
    setError("");
    try {
      const result = await request<Trace>(path + "/trace");
      setTrace(result);
      if (!download) return;
      const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: "application/json" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = `devflow-session-${session.diagnosis_session_id}.json`;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (cause) {
      setError((cause as Error).message);
    }
  }

  async function rewriteFromHistory() {
    setBusy(true);
    setError("");
    try {
      setRewriteResult(await request<ContextRewrite>(path + "/context-rewrite", { question: rewriteQuestion.trim() }));
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <section className="panel retrieval-lab-form" aria-label="连续排查会话">
    <h2>连续排查</h2>
    {session.advanced_profile_id && <p>知识检索配置 Advanced RAG</p>}
    <p role="status">{statuses[session.status]}{session.reason && reasons[session.reason] ? ` · ${reasons[session.reason]}` : ""}</p>
    {!!session.reports.at(-1)?.report.observed_signals.length &&
      <p>当前故障 {session.reports.at(-1)?.report.observed_signals.map((item) => item.symptom).join("、")}</p>}
    <p className="hint">阶段 {session.phase}/{session.max_phases} · 已预留 {session.budget.phases_reserved} 个活动阶段
      · 剩余检索额度 {session.budget.remaining.max_retrievals} 次 · 本阶段限时 {session.budget.per_phase.timeout_seconds} 秒
      · 会话有效至 {new Date(session.expires_at).toLocaleTimeString()}</p>
    {!!session.reports.length && <label>会话报告版本
      <select value={reportPhase ?? ""} onChange={(event) => onSelect(event.target.value ? Number(event.target.value) : null)}>
        <option value="">最新报告</option>
        {session.reports.map((item) => <option key={item.phase} value={item.phase}>第 {item.turn_id} 轮</option>)}
      </select>
    </label>}
    {check && <div>
      <h3>{check.question}</h3>
      {check.subject.name && <p>核查主体 {check.subject.namespace && `${check.subject.namespace}/`}{check.subject.name}</p>}
      <p>{check.action}</p>
      <p className="hint">{check.priority_reason}</p>
      {check.historical_reference && session.incident_statuses?.[
        `${check.historical_reference.incident_id}:${check.historical_reference.version}`] === "CONFIRMED" &&
        <p className="hint">可同时比对下方历史案例中的适用条件和已核查项。</p>}
      {reportPhase === null && check.evidence_numbers.map((number) =>
        <a key={number} href={`#evidence-${number}`}>查看依据 {number} </a>)}
      <label>补充类型<select value={kind} disabled={busy} onChange={(event) => setKind(event.target.value)}>
        <option value="output">命令输出</option><option value="log">脱敏日志</option>
        <option value="affirmative">确认观察</option><option value="counter">发现反证</option>
      </select></label>
      <label>人工核查结果<textarea value={text} onChange={(event) => setText(event.target.value)} maxLength={4000}
        disabled={busy} placeholder="只提交脱敏内容" /></label>
      <div className="simple-actions">
        <button type="button" disabled={busy || !text.trim()} onClick={() => submit()}>提交并继续</button>
        <button type="button" disabled={busy} onClick={() => submit("skip")}>跳过核查</button>
        <button type="button" disabled={busy} onClick={() => submit("unavailable")}>无法取得信息</button>
      </div>
    </div>}
    <div className="simple-actions">
      {session.status === "ACTIVE" && <button type="button" disabled={busy} onClick={() => void update("/resume", {})}>继续已受理阶段</button>}
      {["WAITING", "ACTIVE"].includes(session.status) && <>
        <button type="button" disabled={busy} onClick={() => void update("/close/finish", {})}>结束会话</button>
        <button type="button" disabled={busy} onClick={() => void update("/close/cancel", {})}>取消会话</button>
      </>}
      <button type="button" disabled={busy} onClick={() => void update("")}>刷新会话</button>
      <button type="button" onClick={() => void showTrace(false)}>查看跨轮执行路径</button>
      <button type="button" onClick={() => void showTrace(true)}>下载跨轮 Trace</button>
    </div>
    {trace && <details open><summary>跨轮执行路径</summary>
      <ol>{trace.checkpoints.map((item) => <li key={item.checkpoint_id}>阶段 {item.phase ?? "初始化"}
        {" · "}{item.wait_ids.length ? "人工中断" : item.next.join("、") || "阶段结束"}</li>)}</ol>
      {trace.runs.map((run) => <p key={run.run_id}>第 {run.turn_id} 轮 · {run.trace.map((item) =>
        item.tool_result_summary?.retrieval ? `Advanced RAG (${item.tool_result_summary.retrieval.effective_mode})` : item.tool_name ?? item.node_name).join(" → ")}</p>)}
    </details>}
    {session.conversation_error && <p role="status">历史摘要暂时不可用，排查可继续。</p>}
    {session.conversation && <section aria-label="会话上下文">
      <h3>历史摘要</h3>
      <p>状态 {session.conversation.status} · 原因 {session.conversation.reason}</p>
      {session.conversation.summary && <details open>
        <summary>摘要版本 {session.conversation.summary.version} · 覆盖第 {session.conversation.summary.covered_start}–{session.conversation.summary.covered_phase} 阶段</summary>
        <p>真实摘要调用 · 输入 {session.conversation.summary.usage.input_tokens ?? "—"} / 输出 {session.conversation.summary.usage.output_tokens ?? "—"} Token
          · {session.conversation.summary.usage.elapsed_ms} ms</p>
        <ul>{session.conversation.summary.entries.map(item => <li key={item.id}>阶段 {item.phase} · {item.kind}
          {item.predicate ? ` · ${item.predicate}` : ""}</li>)}</ul>
      </details>}
      <p>估算上下文 {session.conversation.before_estimate} → {session.conversation.after_estimate} Token
        · 窗口 {session.conversation.budget.context} · 输出预留 {session.conversation.budget.output_reserve}
        · 触发阈值 {session.conversation.trigger_threshold}</p>
      <details><summary>最近保留消息（{session.conversation.recent.length}）</summary>
        {session.conversation.recent.map(item => <p key={item.phase} style={{ whiteSpace: "pre-wrap" }}>{item.text}</p>)}
      </details>
      <details><summary>展开原始历史</summary>
        {session.conversation.history.map(item => <p key={item.phase} style={{ whiteSpace: "pre-wrap" }}>阶段 {item.phase} · {item.kind} · {item.text}</p>)}
      </details>
      <label>用会话上下文改写查询<input value={rewriteQuestion} onChange={event => setRewriteQuestion(event.target.value)}
        maxLength={2000} disabled={busy} /></label>
      <button type="button" disabled={busy || rewriteQuestion.trim().length < 2} onClick={() => void rewriteFromHistory()}>试验会话改写</button>
      {rewriteResult && <p>{rewriteResult.rewritten_query ?? rewriteResult.fallback_reason} · 模型调用 {rewriteResult.calls} 次
        · 输入 {rewriteResult.input_tokens ?? "—"} / 输出 {rewriteResult.output_tokens ?? "—"} Token</p>}
    </section>}
    {!!session.decisions.length && <details><summary>核查记录</summary>
      <ol>{session.decisions.map((item) => <li key={item.phase}>阶段 {item.phase} · {outcomes[item.status] ?? item.status}</li>)}</ol>
    </details>}
    {error && <p className="notice error" role="alert">{error}</p>}
  </section>;
}
