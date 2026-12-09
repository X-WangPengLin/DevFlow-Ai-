"use client";

import { useRef, useState, type FormEvent } from "react";
import { useAccount } from "../../components/account-session";
import type { Report } from "./page";

export type Scope = { product: string; product_version: string | null; environment: string | null };
type ReportSource = { session_id?: string; case_id?: string; report_version: number };
type Status = "DRAFT" | "CONFIRMED" | "REVOKED" | "SUPERSEDED";
const statusLabel = { DRAFT: "草稿", CONFIRMED: "人工确认", REVOKED: "已撤销", SUPERSEDED: "已替代" };
const indexLabel = { PENDING: "等待索引", READY: "索引可用", FAILED: "索引失败", UNINDEXED: "未索引" };
const fields = [
  ["symptom_summary", "故障现象摘要", true], ["cause", "已确认原因", true],
  ["confirmation_evidence", "现场确认依据", true], ["verified_checks", "已完成核查", true],
  ["applicability", "适用条件", true], ["exclusions", "不适用条件", false],
  ["resolution", "处理方式", false], ["verification", "处理效果验证", false],
] as const;
type Content = Record<typeof fields[number][0], string | null> & { confirmed_account_id?: string };

export type Incident = Scope & {
  incident_id: string; version: number; base_id: number; session_id: string | null; case_id: string | null;
  report_version: number; report_sha256: string; status: Status; signals: string[]; content: Content;
  index_status: keyof typeof indexLabel; confirmed_by: string | null; confirmed_at: string | null;
  evidence_refs: { document_id: string; filename: string; sha256: string; page: number | null;
    source_start: number; source_end: number }[];
  revocation: { actor: string; reason: string; at: string; account_id?: string } | null;
  embedding_model: string | null; embedding_version: string | null;
  score?: number; current_conflict?: boolean; mismatch_conditions?: string[];
};
type Request = <T>(path: string, body?: object) => Promise<T>;
const api = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export function ScopeFields({ scope, update }: { scope: Scope; update: (value: Scope) => void }) {
  return <>
    <label>产品<select value={scope.product} onChange={(event) => update({ ...scope, product: event.target.value })}>
      <option>Kubernetes</option><option>Docker</option><option>NGINX</option>
    </select></label>
    <label>产品版本<input value={scope.product_version ?? ""} maxLength={180}
      onChange={(event) => update({ ...scope, product_version: event.target.value || null })} /></label>
    <label>适用环境<input value={scope.environment ?? ""} maxLength={180}
      onChange={(event) => update({ ...scope, environment: event.target.value || null })} /></label>
  </>;
}

function Source({ row }: { row: Incident }) {
  const query = new URLSearchParams({ base: String(row.base_id) });
  if (row.session_id) {
    query.set("session", row.session_id);
    query.set("phase", String(row.report_version));
  } else if (row.case_id) {
    query.set("case", row.case_id);
    query.set("revision", String(row.report_version));
  }
  return <details><summary>查看案例来源与确认依据</summary>
    <p><a href={`/diagnosis?${query}`} target="_blank" rel="noreferrer">原始诊断报告 · 版本 {row.report_version}</a></p>
    <p>报告 SHA-256 <code>{row.report_sha256}</code></p>
    <p>确认人{row.content.confirmed_account_id ? "（登录账号）" : "（本地声明）"} {row.confirmed_by ?? "待确认"}{row.confirmed_at && ` · ${new Date(row.confirmed_at).toLocaleString()}`}</p>
    {fields.filter(([key]) => row.content[key]).map(([key, label]) => <p key={key}>{label}　{row.content[key]}</p>)}
    {row.evidence_refs.length > 0 && <ul>{row.evidence_refs.map((ref) =>
      <li key={`${ref.document_id}:${ref.page}:${ref.source_start}`}>
        <a href={`${api}/api/documents/${ref.document_id}/text${ref.page ? `?page=${ref.page}` : ""}`}
          target="_blank" rel="noreferrer">{ref.filename}</a> · {ref.page ? `第 ${ref.page} 页 · ` : ""}{ref.source_start}–{ref.source_end}
        {" · "}<code>{ref.sha256}</code>
      </li>)}</ul>}
    {row.revocation && <p>撤销人{row.revocation.account_id ? "（登录账号）" : "（本地声明）"} {row.revocation.actor} · {new Date(row.revocation.at).toLocaleString()} · {row.revocation.reason}</p>}
  </details>;
}

export function IncidentExperience({ rows, statuses, shown }: {
  rows: Incident[]; statuses: Record<string, string>; shown: boolean;
}) {
  if (!shown && !rows.length) return null;
  return <section className="panel" aria-label="历史案例经验"><h2>历史案例经验</h2>
    <p>这些记录只用于比对历史核查与适用条件。当前报告的原因判断依据本次现场观察和技术引用。</p>
    {!rows.length && <p>本轮报告没有关联的历史案例。可在执行记录中查看检索情况。</p>}
    {rows.map((row) => {
      const latest = statuses[`${row.incident_id}:${row.version}`] as Status | undefined;
      return <article key={`${row.incident_id}:${row.version}`}>
        <h3>{row.content.symptom_summary}</h3>
        <p>历史确认原因　{row.content.cause}</p>
        <p>案例版本 {row.version} · 当前状态 {latest ? statusLabel[latest] ?? latest : "待刷新"}
          {typeof row.score === "number" && ` · 语义相关性 ${row.score.toFixed(3)}`}</p>
        <p>{row.product} · {row.product_version ?? "版本未知"} · {row.environment ?? "环境未知"}</p>
        {row.mismatch_conditions?.length ? <p>{row.mismatch_conditions.join("、")}</p> : null}
        {row.current_conflict && <p>当前现场有反证或冲突。按本次现场证据判断。</p>}
        <Source row={row} />
      </article>;
    })}
  </section>;
}

export function IncidentWorkspace({ base, report, source, defaults, request, onChange }: {
  base: string; report?: Report; source?: ReportSource; defaults: Scope; request: Request; onChange: () => void;
}) {
  const account = useAccount();
  const [scope, setScope] = useState(defaults);
  const [rows, setRows] = useState<Incident[] | null>(null);
  const [history, setHistory] = useState<Incident[]>([]);
  const [revision, setRevision] = useState<Incident | null>(null);
  const [revoking, setRevoking] = useState<Incident | null>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [formKey, setFormKey] = useState(0);
  const pending = useRef<{ body: string; id: string } | null>(null);
  const path = `/api/knowledge-bases/${base}/incidents`;
  const subjects = (report?.observation_states ?? []).map((state, index) => ({ ...state, index })).filter(
    (state) => state.status === "ACTIVE" && state.subject.type !== "ambiguous");

  async function action(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    setMessage("");
    try { await work(); }
    catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  }

  async function refresh() {
    setRows(await request<Incident[]>(path));
  }

  function archive(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!source) return;
    const form = new FormData(event.currentTarget);
    const button = (event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null;
    const body = {
      ...scope, ...source, expected_version: revision?.version ?? null,
      ...Object.fromEntries(fields.map(([key]) => [key, String(form.get(key) ?? "").trim() || null])),
      subject_index: Number(form.get("subject_index")), confirmed_by: account.username ?? form.get("confirmed_by"),
      confirm: button?.value === "confirm" && form.has("confirm"), redacted: form.has("redacted"),
    };
    if (button?.value === "confirm" && !body.confirm) {
      setError("请明确确认你已核实故障原因和现场证据。");
      return;
    }
    const signature = JSON.stringify([revision?.incident_id, body]);
    if (pending.current?.body !== signature) pending.current = { body: signature, id: crypto.randomUUID() };
    const requestId = pending.current.id;
    void action(async () => {
      const row = await request<Incident>(revision ? `${path}/${revision.incident_id}/versions` : path,
        { ...body, request_id: requestId });
      setMessage(`案例版本 ${row.version} · ${statusLabel[row.status]} · ${indexLabel[row.index_status]}`);
      pending.current = null;
      setRevision(null);
      setFormKey((current) => current + 1);
      if (revision) setHistory(await request<Incident[]>(`${path}/${row.incident_id}`));
      await refresh();
      onChange();
    });
  }

  return <section className="panel retrieval-lab-form" aria-label="长期故障记忆">
    <h2>长期故障记忆</h2>
    {source && subjects.length > 0 && <details open={!!revision}>
      <summary>{revision ? `修订案例版本 ${revision.version}` : `归档当前所选报告版本 ${source.report_version}`}</summary>
      <p>只填写脱敏的现场证据、核查结果和适用条件。确认人由操作人自行填写，系统记录实际时间。</p>
      <form className="retrieval-lab-form" aria-label="归档案例" onSubmit={archive} key={formKey}>
        <fieldset disabled={busy}>
          <ScopeFields scope={scope} update={setScope} />
          <label>现场主体<select name="subject_index">{subjects.map((state) =>
            <option key={state.index} value={state.index}>{[state.subject.namespace, state.subject.name].filter(Boolean).join("/") || "未命名主体"}
              {" · "}{state.predicate}</option>)}</select></label>
          {fields.map(([key, label, required]) => <label key={key}>{label}
            <textarea name={key} required={required} minLength={2} maxLength={500} defaultValue={revision?.content[key] ?? ""} /></label>)}
          {account.username ? <p>确认人 {account.username}（登录账号）</p> : <label>确认人<input name="confirmed_by" required maxLength={180} /></label>}
          <label><input type="checkbox" name="redacted" required style={{ width: "auto" }} /> 已脱敏</label>
          <label><input type="checkbox" name="confirm" style={{ width: "auto" }} /> 我已核实原因和现场证据</label>
          <div className="simple-actions">
            <button type="submit" value="confirm">保存已确认案例</button>
            <button type="submit" value="draft">保存草稿</button>
            {revision && <button type="button" onClick={() => { setRevision(null); setFormKey(formKey + 1); }}>取消修订</button>}
          </div>
        </fieldset>
      </form>
    </details>}
    <button type="button" disabled={busy} onClick={() => void action(refresh)}>查看本知识库案例</button>
    {rows && !rows.length && <p>该知识库暂无归档案例。</p>}
    {rows?.map((row) => <article key={row.incident_id}>
      <h3>{row.content.symptom_summary}</h3><p>版本 {row.version} · {statusLabel[row.status]} · {indexLabel[row.index_status]}</p>
      <Source row={row} />
      <div className="simple-actions">
        <button type="button" disabled={busy} onClick={() => void action(async () =>
          setHistory(await request<Incident[]>(`${path}/${row.incident_id}`)))}>查看案例版本</button>
        {source && subjects.length > 0 && <button type="button" disabled={busy} onClick={() => {
          setRevision(row); setScope(row); setFormKey(formKey + 1);
        }}>用所选报告修订为新版本</button>}
        {row.status === "CONFIRMED" && <button type="button" disabled={busy} onClick={() => setRevoking(row)}>撤销确认</button>}
        {row.status === "CONFIRMED" && row.index_status !== "READY" && <button type="button" disabled={busy} onClick={() =>
          void action(async () => { await request(`${path}/${row.incident_id}/versions/${row.version}/index`, {}); await refresh(); onChange(); })}>重试索引</button>}
      </div>
    </article>)}
    {history.length > 0 && <section aria-label="案例版本历史"><h3>案例版本历史</h3>{history.map((row) =>
      <div key={row.version}><p>版本 {row.version} · {statusLabel[row.status]}</p><Source row={row} /></div>)}</section>}
    {revoking && <form aria-label="撤销案例确认" onSubmit={(event) => {
      event.preventDefault();
      const body = new FormData(event.currentTarget);
      void action(async () => {
        await request(`${path}/${revoking.incident_id}/revoke`, {
          expected_version: revoking.version, actor: account.username ?? body.get("actor"), reason: body.get("reason"),
        });
        setRevoking(null);
        setMessage("该案例确认已撤销。");
        if (history[0]?.incident_id === revoking.incident_id) setHistory(await request<Incident[]>(`${path}/${revoking.incident_id}`));
        await refresh();
        onChange();
      });
    }}>
      {account.username ? <p>撤销人 {account.username}（登录账号）</p> : <label>撤销人<input name="actor" required maxLength={180} /></label>}
      <label>撤销或不再适用的理由<textarea name="reason" required minLength={2} maxLength={500} /></label>
      <button disabled={busy}>提交撤销</button>
      <button type="button" disabled={busy} onClick={() => setRevoking(null)}>取消</button>
    </form>}
    {error && <p role="alert">{error}</p>}{message && <p role="status">{message}</p>}
  </section>;
}
