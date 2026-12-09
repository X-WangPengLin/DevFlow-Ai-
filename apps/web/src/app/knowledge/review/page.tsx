"use client";

import { useEffect, useState } from "react";

import { useAccount } from "../../../components/account-session";

const api = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
type Decision = "approve" | "reject" | "needs_revision";
type Item = { id: string; question: string; answer: string; source: string; source_url: string;
  evidence: string; conclusion: string; mechanical_ok: boolean; historical_rank: number | null;
  version: string; decision: Decision | null };
type Baseline = { state: string; reason?: string };
type State = { items: Item[]; completed: number; approved: number; baseline?: Baseline };
const label = (d: Decision | null) => d === "approve" ? "已通过" : d === "reject" ? "不通过" : d === "needs_revision" ? "需要修改" : "待审核";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${api}${path}`, { ...init, cache: "no-store" });
  if (!response.ok) throw new Error(`${response.status}：${await response.text()}`);
  return response.json();
}

export default function ReviewPage() {
  const [state, setState] = useState<State | null>(null);
  const [selectedId, setSelectedId] = useState("");
  const account = useAccount();
  const [actor, setActor] = useState("");
  const identity = account.username || actor.trim();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [filter, setFilter] = useState("remaining");
  const [baseline, setBaseline] = useState<Baseline>({ state: "waiting_for_review" });

  useEffect(() => {
    try {
      setActor(window.localStorage.getItem("devflow-m1-reviewer") ?? "");
    } catch {
      // The audit API still works when browser storage is unavailable.
    }
    request<State>("/api/evaluation/simple")
      .then((next) => { setState(next); setBaseline(next.baseline ?? { state: "waiting_for_review" }); setSelectedId(next.items.find((item) => !item.decision)?.id ?? next.items[0]?.id ?? ""); })
      .catch((cause: Error) => setError(cause.message));
    const timer = window.setInterval(() => request<Baseline>("/api/evaluation/simple/baseline").then(setBaseline).catch(() => {}), 5000);
    return () => window.clearInterval(timer);
  }, []);

  const items = state?.items ?? [];
  const selected = items.find((item) => item.id === selectedId);
  const visible = items.filter((item) => filter === "all" || filter === "remaining" && !item.decision || filter === item.decision);

  async function decide(decision: Decision) {
    if (!selected || !identity || busy) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await request<{ state: State | null; export: string | null; warning: string | null }>(`/api/evaluation/simple/${selected.id}/decisions`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision, actor: identity, version: selected.version, note }),
      });
      setMessage(result.warning ?? (result.export
        ? "50 题均已通过，开发诊断题集已生成。"
        : `${selected.id} 已保存：${label(decision)}。`));
      setNote("");
      if (result.state) {
        setState(result.state);
        setSelectedId(result.state.items.find((item) => !item.decision)?.id ?? selected.id);
      }
      try {
        window.localStorage.setItem("devflow-m1-reviewer", actor.trim());
      } catch {
        // Browser storage is optional; the decision has already been saved.
      }
    } catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  }

  async function startBaseline() {
    setBusy(true);
    setError("");
    try {
      await request("/api/evaluation/simple/baseline/run", { method: "POST" });
      setBaseline({ state: "running" });
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <main className="workspace review-workspace">
    <header className="workspace-header"><a href="/knowledge/test">← 知识库验收台</a><a href="/knowledge/pilot-review">独立试点审核</a></header>
    <div className="workspace-intro"><span className="section-kicker">M1 题目审核</span><h1>看问题和原文，选一个结果</h1><p>技术检查已由系统完成。你只需判断参考答案是否符合官方原文；有疑问就选“需要修改”。</p></div>
    <div className="review-summary"><strong>已审 {state?.completed ?? 0} / 50</strong><span>通过 {state?.approved ?? 0}</span><span>未审 {50 - (state?.completed ?? 0)}</span></div>
    <p className="hint"><a href={`${api}/api/evaluation/simple/report`}>下载中文审核进度报告</a> · 此 50 题用于开发诊断，独立测试集另行审核。</p>
    {baseline.state === "running" && <div className="notice success">全部题目已通过，正在生成开发诊断集基线报告…</div>}
    {baseline.state === "complete" && <div className="notice success"><a href={`${api}/api/evaluation/simple/baseline/report`}>下载 Dense 基线报告</a></div>}
    {baseline.state === "failed" && <div className="notice error">基线生成失败：{baseline.reason}</div>}
    {state?.approved === 50 && ["failed", "waiting_for_review"].includes(baseline.state) &&
      <button type="button" disabled={busy} onClick={() => void startBaseline()}>生成基线报告</button>}
    {error && <div className="notice error" role="alert">{error}</div>}
    {message && <div className="notice success" role="status">{message}</div>}
    <div className="review-grid">
      <section className="panel review-list"><h2>题目</h2><label>查看<select value={filter} onChange={(event) => setFilter(event.target.value)}><option value="remaining">未审核</option><option value="all">全部</option><option value="approve">已通过</option><option value="reject">不通过</option><option value="needs_revision">需要修改</option></select></label>
        <ul>{visible.map((item) => <li key={item.id}><button type="button" className={item.id === selectedId ? "selected" : ""} onClick={() => { setSelectedId(item.id); setNote(""); }}><small>{item.id} · {label(item.decision)}{item.historical_rank ? " · 检索困难，优先核对" : ""}</small><span>{item.question}</span></button></li>)}</ul>
      </section>
      <section className="panel review-detail">{selected ? <>
        <div className="review-title"><span className="section-kicker">{selected.id} · {label(selected.decision)}</span><h2>{selected.question}</h2></div>
        <div className="simple-answer"><h3>参考答案</h3><p>{selected.answer}</p></div>
        <dl className="review-meta"><div><dt>官方来源</dt><dd>{selected.source_url ? <a href={selected.source_url} target="_blank" rel="noreferrer">{selected.source} ↗</a> : selected.source}</dd></div></dl>
        <div className="review-source"><p>与答案对应的原文</p><pre>{selected.evidence || "这是一道无法从当前语料回答的题；请判断该结论是否合理。"}</pre></div>
        <div className={selected.mechanical_ok ? "simple-conclusion" : "notice error"}><strong>Codex 自动检查：</strong>{selected.conclusion}</div>
        <div className="review-form"><h3>你的判断</h3>{account.mode === "demo" ? <label>审核人姓名（只需填写一次）<input value={actor} onChange={(event) => setActor(event.target.value)} placeholder="填写真实姓名" autoComplete="name" /></label> : <p>审核人 {account.username}</p>}
          <label>补充说明（可选）<textarea value={note} onChange={(event) => setNote(event.target.value)} placeholder="如发现问题，可以简短说明" /></label>
          <div className="simple-actions"><button type="button" disabled={busy || !identity || !selected.mechanical_ok} onClick={() => void decide("approve")}>通过</button><button type="button" disabled={busy || !identity} onClick={() => void decide("reject")}>不通过</button><button type="button" disabled={busy || !identity} onClick={() => void decide("needs_revision")}>需要修改</button></div>
          <p className="hint">点击即保存并转到下一道未审题。已保存的题目可在“全部”中查看或重新选择；系统保留每次决定的记录。</p>
        </div>
      </> : <p className="hint">正在读取题目…</p>}</section>
    </div>
  </main>;
}
