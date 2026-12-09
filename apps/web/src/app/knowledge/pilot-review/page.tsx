"use client";

import { useEffect, useState } from "react";

import { useAccount } from "../../../components/account-session";

const api = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
type Evidence = { source_id: string; source_path: string; source_url: string; revision: string; sha256: string; start: number; end: number; text: string };
type Question = { id: string; product: string; question: string; answerable: boolean; expected_answer: string | null;
  evidence: Evidence[]; negative_rationale: string | null; negative_scope_source_ids: string[]; negative_scope_dependency_ids: string[];
  question_version: string; review_progress: Record<string, boolean>; needs_adjudication: boolean };
type Listing = { dataset_sha256: string; history_head: string | null; questions: Question[] };
type Event = { sequence: number; role: string; decision: string; actor: string; reason: string;
  reviewed_at: string; question_version: string; event_hash: string };

async function read<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${api}${path}`, { ...init, cache: "no-store" });
  if (!response.ok) throw new Error(`${response.status}: ${await response.text()}`);
  return response.json();
}

export default function PilotReviewPage() {
  const [listing, setListing] = useState<Listing | null>(null);
  const [selectedId, setSelectedId] = useState("");
  const [role, setRole] = useState("owner");
  const [decision, setDecision] = useState("pending");
  const account = useAccount();
  const [actor, setActor] = useState("");
  const identity = account.username || actor.trim();
  const [reason, setReason] = useState("");
  const [verified, setVerified] = useState(false);
  const [history, setHistory] = useState<Event[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    read<Listing>("/api/pilot/questions").then((data) => {
      setListing(data); setSelectedId(data.questions[0]?.id ?? "");
    }).catch((cause: Error) => setError(cause.message));
  }, []);

  const selected = listing?.questions.find((item) => item.id === selectedId);
  useEffect(() => { setDecision("pending"); setReason(""); setVerified(false); setHistory(null); setMessage(""); }, [selectedId]);

  async function save() {
    if (!selected) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const event = await read<Event>(`/api/pilot/questions/${selected.id}/reviews`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question_version: selected.question_version, role: account.review_role ?? role, decision, actor: identity, reason, verified }),
      });
      setMessage(`已保存第 ${event.sequence} 条审核记录（${event.reviewed_at}）。`);
      setListing(await read<Listing>("/api/pilot/questions"));
      setDecision("pending"); setActor(""); setReason(""); setVerified(false); setHistory(null);
    } catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  }

  async function showHistory() {
    if (!selected) return;
    setError("");
    try { setHistory(await read<Event[]>(`/api/pilot/questions/${selected.id}/history`)); }
    catch (cause) { setError((cause as Error).message); }
  }

  return <main className="workspace review-workspace">
    <header className="workspace-header"><a href="/knowledge">← 知识库</a><a href="/knowledge/review">旧 50 题审核 ↗</a></header>
    <section className="workspace-intro"><h1>M1 独立试点题人工审核</h1>
      <p>仅记录人工决定。负责人、第二审核人和分歧裁决分别留痕；两位审核人应独立核对原件。提交前请填写自己的真实姓名。</p></section>
    {error && <p className="notice error">{error}</p>}{message && <p className="notice">{message}</p>}
    <div className="review-grid">
      <aside className="panel review-list"><h2>候选题（{listing?.questions.length ?? 0}）</h2>
        <p className="hint">题集 SHA-256：<code>{listing?.dataset_sha256 ?? "加载中"}</code></p>
        <ul>{listing?.questions.map((item) => <li key={item.id}><button type="button" className={item.id === selectedId ? "selected" : ""} onClick={() => setSelectedId(item.id)}>
          <small>{item.id} · {item.product}</small><span>{item.question}</span>
          <small>负责人 {item.review_progress.owner ? "已提交" : "未提交"} · 第二审核 {item.review_progress.second ? "已提交" : "未提交"}</small>
        </button></li>)}</ul></aside>
      <section className="panel">
        {selected ? <><h2>{selected.id}</h2><p>{selected.question}</p>
          <h3>标准答案</h3><p className="answer">{selected.answerable ? selected.expected_answer : "当前固定语料证据不足，应拒答。"}</p>
          <h3>原文证据与来源</h3>
          {selected.answerable ? selected.evidence.map((item, index) => <div className="citation" key={`${item.source_id}-${index}`}>
            <a href={item.source_url} target="_blank" rel="noreferrer">{item.source_id} · 官方固定提交原件 ↗</a>
            <small>{item.source_path} · {item.revision}</small><small>SHA-256 {item.sha256} · 字符 [{item.start}, {item.end})</small>
            <blockquote>{item.text}</blockquote>
          </div>) : <><p>{selected.negative_rationale}</p><p className="hint">核查范围：{[...selected.negative_scope_source_ids, ...selected.negative_scope_dependency_ids].join("、")}</p></>}
          <p className="hint">题目版本：<code>{selected.question_version}</code></p>
          <h3>保存人工审核</h3>
          <label>审核阶段<select disabled={account.mode === "session"} value={account.review_role ?? role} onChange={(event) => { setRole(event.target.value); setDecision("pending"); setActor(""); setReason(""); setVerified(false); }}>
            <option value="owner">项目负责人单人审核</option><option value="second">第二审核人独立复核</option><option value="adjudicator">分歧裁决</option>
          </select></label>
          <label>决定<select value={decision} onChange={(event) => setDecision(event.target.value)}>
            <option value="pending">待定 pending</option><option value="approved">批准 approved</option><option value="rejected">退回 rejected</option>
          </select></label>
          {account.mode === "demo" ? <label>真实操作人姓名<input value={actor} onChange={(event) => setActor(event.target.value)} placeholder="请本人填写" /></label> : <p>审核人 {account.username}</p>}
          <label>理由<textarea value={reason} onChange={(event) => setReason(event.target.value)} placeholder="记录核对依据、缺口或退回原因" /></label>
          <label className="row"><input type="checkbox" checked={verified} onChange={(event) => setVerified(event.target.checked)} style={{ width: "auto" }} /> 我已亲自核对原始来源和证据</label>
          <div className="row"><button type="button" disabled={busy || !identity || !reason.trim()} onClick={save}>保存审核记录</button>
            {selected.review_progress.second && <button type="button" onClick={showHistory}>查看不可覆盖历史</button>}</div>
          {selected.needs_adjudication && <p className="notice error">两位审核人结论不同，需要独立裁决。</p>}
          {history?.map((event) => <div className="citation" key={event.sequence}><strong>#{event.sequence} · {event.role} · {event.decision}</strong>
            <small>{event.actor} · {event.reviewed_at} · 版本 {event.question_version}</small><p>{event.reason}</p><small>事件哈希 {event.event_hash}</small></div>)}
        </> : <p>加载题目中…</p>}
      </section>
    </div>
  </main>;
}
