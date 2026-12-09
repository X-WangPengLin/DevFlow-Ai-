"use client";

import { FormEvent, useEffect, useState } from "react";

const api = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
const strategies = [
  { key: "dense", name: "Dense", description: "按语义相似度检索" },
  { key: "bm25", name: "BM25", description: "按关键词匹配检索" },
  { key: "rrf", name: "RRF", description: "融合两路检索排名" },
  { key: "rerank", name: "规则 Rerank", description: "按关键词覆盖和顺序重排融合候选" },
  { key: "guarded_rrf", name: "Dense 优先融合", description: "保留 Dense 前三，再按 RRF 排名补充" },
  { key: "dense_cross_encoder", name: "Dense + Cross-Encoder", description: "用模型重排 Dense 候选" },
  { key: "hybrid_cross_encoder", name: "RRF + Cross-Encoder", description: "用模型重排融合候选" },
] as const;

type Base = { id: number; name: string };
type Facet = { product: string | null; version: string | null };
type Hit = { chunk_id: number; filename: string; heading: string | null; excerpt: string;
  source_url: string | null; page: number | null; rank: number; score: number;
  dense_rank?: number; bm25_rank?: number; rrf_rank?: number; product_version: string | null; protected?: boolean;
  dense_score?: number | null; bm25_score?: number | null; rrf_score?: number | null;
  pre_rerank_rank?: number; rerank_rank?: number | null; rerank_score?: number | null;
  source_start: number | null; source_end: number | null };
type Stage = { elapsed_ms: number; total_ms: number; candidate_count: number; hits: Hit[];
  input_candidate_count?: number;
  requested_mode: string; effective_mode: string | null; rerank_executed: boolean;
  degradation_reason: string | null; model?: { model: string; revision: string; inference_ms?: number; truncated?: number } };
type Profile = {
  id: string; name: string; config: { documents: string[]; child_target: number };
  stats: { parents: number; children: number };
};
type ParentContext = {
  parent_id: string; excerpt: string; section_path: string[]; page: number | null;
  source_start: number; source_end: number;
};
type ChildHit = Omit<Hit, "chunk_id"> & {
  chunk_id: string; parent_id: string; section_path: string[];
  token_trace?: { pair_truncated: boolean; passage_tokens: number; passage_kept_tokens: number;
    passage_last_offset: number | null; max_length: number };
};
type ParentChildResult = {
  profile: Profile; question: string; total_elapsed_ms: number; candidate_limit: number;
  parents: Record<string, ParentContext>;
  stages: Record<string, { hits: ChildHit[]; effective_mode: string | null; elapsed_ms: number;
    model?: { executed: boolean; reason?: string; truncated?: number };
    parent_trace: { parent_id: string; child_ranks: number[] }[] }>;
};

function HierarchyResults({ trace }: { trace: ParentChildResult }) {
  return <>
    <h2>父子索引检索结果</h2>
    <p className="hint">{trace.profile.name} · {trace.profile.stats.children} 个子块 / {trace.profile.stats.parents} 个父块
      · 候选上限 {trace.candidate_limit} · {trace.total_elapsed_ms} ms</p>
    <div className="retrieval-lab-results">
      {strategies.map(({ key, name }) => {
        const stage = trace.stages[key];
        if (!stage) return null;
        return <section className="panel" key={key}>
          <h3>Child {name}</h3>
          <p className="hint">有效模式 {stage.effective_mode ?? "未执行"} · {stage.elapsed_ms} ms · {stage.parent_trace.length} 个唯一父块
            {stage.model?.executed && ` · 精排截断 ${stage.model.truncated ?? 0} 对`}</p>
          {stage.model?.reason && <p role="status">{stage.model.reason}</p>}
          <ol>{stage.hits.map(hit => <li key={hit.chunk_id}>
            <strong>第 {hit.rank} 位 · {hit.filename}</strong>
            <small>{hit.section_path.join(" › ") || "无标题"} · 字符 {hit.source_start}–{hit.source_end}</small>
            <small>Child {hit.chunk_id.slice(0, 10)} · Parent {hit.parent_id.slice(0, 10)}</small>
            {hit.pre_rerank_rank && <small>精排前 {hit.pre_rerank_rank} → {hit.rank} · 分数 {hit.rerank_score?.toFixed(4)}</small>}
            {hit.token_trace && <small>{hit.token_trace.pair_truncated ? "精排输入已截断" : "精排输入未截断"}
              · 文本 Token {hit.token_trace.passage_kept_tokens}/{hit.token_trace.passage_tokens}
              · 窗口 {hit.token_trace.max_length} · 保留至模型输入字符 {hit.token_trace.passage_last_offset ?? "—"}</small>}
            <details><summary>查看命中的 Child 原文</summary><blockquote>{hit.excerpt}</blockquote></details>
          </li>)}</ol>
          {stage.parent_trace.map(({ parent_id, child_ranks }) => {
            const parent = trace.parents[parent_id];
            return <details key={parent_id}><summary>展开 Parent 上下文 · 对应 Child 排名 {child_ranks.join("、")}</summary>
              <p>{parent.section_path.join(" › ") || "无标题"} · {parent.page ? `第 ${parent.page} 页 · ` : ""}
                原文字符 {parent.source_start}–{parent.source_end}</p><blockquote>{parent.excerpt}</blockquote>
            </details>;
          })}
        </section>;
      })}
    </div>
  </>;
}

type PackingMode = "child" | "parent" | "packed";
type PackedEvidence = {
  number: number; evidence_id: string; filename: string; excerpt: string;
  source_start: number; source_end: number; page: number | null; source_url: string | null;
  kind: string; estimated_tokens: number; verified: boolean;
};
type PackingTrace = {
  answer: string; answerable: boolean; reason: string | null; retrieval: ParentChildResult;
  total_elapsed_ms: number; citations: PackedEvidence[];
  pack: {
    evidence: PackedEvidence[];
    decisions: { phase: string; status: string; reason: string; attempted_estimated_tokens?: number;
      document_id?: string; source_start?: number; source_end?: number }[];
    elapsed_ms: number;
    budget: { context_tokens: number; output_reserve: number; evidence_available: number;
      evidence_estimate: number; prompt_estimate_with_template: number; history_estimate: number };
  };
  generation: { model: string; called: boolean; input_tokens: number | null; output_tokens: number | null };
};

function PackedResults({ trace }: { trace: PackingTrace }) {
  const { pack, generation } = trace;
  return <>
    <article className="panel">
      <h2>证据问答结果</h2>
      <p style={{ whiteSpace: "pre-wrap" }}>{trace.answer}</p>
      {trace.reason && <p role="status">结果状态　{trace.reason}</p>}
      <p className="hint">模型 {generation.model} · 估算证据 {pack.budget.evidence_estimate}/{pack.budget.evidence_available}
        {" · 估算输入 "}{pack.budget.prompt_estimate_with_template} · 上下文 {pack.budget.context_tokens}
        {" · 预留输出 "}{pack.budget.output_reserve} Token</p>
      <p className="hint">实际输入 {generation.input_tokens ?? "—"} · 实际输出 {generation.output_tokens ?? "—"} Token
        {" · 组装 "}{pack.elapsed_ms} ms · 总耗时 {trace.total_elapsed_ms} ms</p>
      {trace.citations.map(evidence => <details key={evidence.evidence_id}>
        <summary>展开引用 [{evidence.number}] · {evidence.filename} · 字符 {evidence.source_start}–{evidence.source_end}</summary>
        <blockquote>{evidence.excerpt}</blockquote>
        {evidence.source_url && /^https?:\/\//i.test(evidence.source_url) &&
          <a href={evidence.source_url} target="_blank" rel="noreferrer">官方来源</a>}
      </details>)}
    </article>
    <article className="panel">
      <h2>最终 Evidence Pack</h2>
      {!pack.evidence.length && <p>没有证据通过预算检查。</p>}
      {pack.evidence.map(evidence => <details key={evidence.evidence_id}>
        <summary>[{evidence.number}] {evidence.filename} · {evidence.kind} · 估算 {evidence.estimated_tokens} Token</summary>
        <p>已核验原文 · {evidence.page ? `第 ${evidence.page} 页 · ` : ""}字符 {evidence.source_start}–{evidence.source_end}</p>
        <blockquote>{evidence.excerpt}</blockquote>
      </details>)}
      <details><summary>查看保留、合并和丢弃记录</summary>
        <ul>{pack.decisions.map((item, i) => <li key={i}>
          {item.phase} · {item.status} · {item.reason}
          {item.source_start !== undefined && ` · 字符 ${item.source_start}–${item.source_end}`}
        </li>)}</ul>
      </details>
    </article>
    <HierarchyResults trace={trace.retrieval} />
  </>;
}

type RewriteStrategy = "original" | "rewrite" | "union";
type RewriteTrace = {
  question: string; corpus_chunks: number; total_elapsed_ms: number;
  requested_strategy: RewriteStrategy; effective_strategy: RewriteStrategy;
  dense_attempts: number; bm25_attempts: number; config: { candidate_limit: number };
  rewrite: { original_query: string; rewritten_query: string | null; validation_status: string;
    fallback_reason: string | null; model?: string; calls: number; elapsed_ms: number;
    input_tokens?: number | null; output_tokens?: number | null; input_tokens_estimate?: number };
  branches: Partial<Record<"original" | "rewrite", { dense: Hit[]; bm25: Hit[] }>>;
  paths: Partial<Record<RewriteStrategy, { dense: { hits: Hit[] };
    dense_candidates: Hit[]; bm25_candidates: Hit[]; rrf: Hit[];
    hybrid_cross_encoder?: { hits: Hit[]; elapsed_ms: number; model: { executed: boolean; reason?: string } } }>>;
};
const strategyLabels = { original: "Original", rewrite: "Rewrite", union: "Union" };

type Comparison = { question: string; top_k: number; corpus_chunks: number;
  filters: { product: string | null; product_version: string | null };
  config: { candidate_limit: number; bm25_k1: number; bm25_b: number; rrf_k: number };
  total_elapsed_ms: number;
  stages: Partial<Record<(typeof strategies)[number]["key"], Stage>> };

function RewriteHits({ title, hits }: { title: string; hits: Hit[] }) {
  return <details><summary>{title} · {hits.length} 条</summary>
    {hits.length ? <ol>{hits.map((hit) => <li key={hit.chunk_id}>
      <strong>第 {hit.rank} 位 · {hit.filename}</strong>
      {hit.page && <small>第 {hit.page} 页</small>}
      {hit.source_start !== null && <small>字符 {hit.source_start}–{hit.source_end}</small>}
      <details><summary>查看原文</summary><blockquote>{hit.excerpt}</blockquote></details>
    </li>)}</ol> : <p>没有候选片段。</p>}
  </details>;
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(api + path, { ...options, cache: "no-store" });
  const body = await response.json();
  if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : `请求失败（${response.status}）`);
  return body;
}

export default function RetrievalPlayground() {
  const [bases, setBases] = useState<Base[]>([]);
  const [baseId, setBaseId] = useState("");
  const [question, setQuestion] = useState("");
  const [topK, setTopK] = useState(5);
  const [indexMode, setIndexMode] = useState<"flat" | "parent-child">("flat");
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [profileId, setProfileId] = useState("");
  const [rerankHeading, setRerankHeading] = useState(false);
  const [parentChildResult, setParentChildResult] = useState<ParentChildResult | null>(null);
  const [packingMode, setPackingMode] = useState<PackingMode | "off">("off");
  const [packingBudget, setPackingBudget] = useState(4200);
  const [packingRewrite, setPackingRewrite] = useState(false);
  const [packingTrace, setPackingTrace] = useState<PackingTrace | null>(null);
  const [includeModel, setIncludeModel] = useState(false);
  const [rewriteEnabled, setRewriteEnabled] = useState(false);
  const [rewriteStrategy, setRewriteStrategy] = useState<RewriteStrategy>("original");
  const [rewriteTrace, setRewriteTrace] = useState<RewriteTrace | null>(null);
  const [caseId, setCaseId] = useState("");
  const [facets, setFacets] = useState<Facet[]>([]);
  const [product, setProduct] = useState("");
  const [version, setVersion] = useState("");
  const [result, setResult] = useState<Comparison | null>(null);
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    request<Base[]>("/api/knowledge-bases")
      .then((items) => { setBases(items); setBaseId(items.length ? String(items[0].id) : ""); })
      .catch((cause: Error) => setError(cause.message))
      .finally(() => setLoaded(true));
  }, []);

  useEffect(() => {
    if (!baseId) return;
    const controller = new AbortController();
    request<Facet[]>(`/api/knowledge-bases/${baseId}/retrieval-facets`, { signal: controller.signal })
      .then(setFacets)
      .catch((cause: Error) => { if (!controller.signal.aborted) setError(cause.message); });
    return () => controller.abort();
  }, [baseId]);

  useEffect(() => {
    if (!baseId || indexMode !== "parent-child") return;
    const controller = new AbortController();
    request<Profile[]>(`/api/knowledge-bases/${baseId}/parent-child-profiles`, { signal: controller.signal })
      .then(items => {
        if (controller.signal.aborted) return;
        setProfiles(items);
        setProfileId(items.find(p => !p.config.documents.length)?.id ?? items[0]?.id ?? "");
      })
      .catch((cause: Error) => { if (!controller.signal.aborted) setError(cause.message); });
    return () => controller.abort();
  }, [baseId, indexMode]);

  const products = [...new Set(facets.flatMap((facet) => facet.product ? [facet.product] : []))];
  const versions = [...new Set(facets.filter((facet) => !product || facet.product === product)
    .flatMap((facet) => facet.version ? [facet.version] : []))];

  async function compare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setResult(null);
    setRewriteTrace(null);
    setParentChildResult(null);
    setPackingTrace(null);
    try {
      if (indexMode === "parent-child" && packingMode !== "off") {
        setPackingTrace(await request<PackingTrace>(`/api/knowledge-bases/${baseId}/packed-answer`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ question: question.trim(), top_k: topK, profile_id: profileId,
            product: product || null, product_version: version || null, cross_encoder: includeModel,
            rerank_heading: rerankHeading, mode: packingMode, evidence_tokens: packingBudget, rewrite: packingRewrite }),
        }));
        return;
      }
      if (indexMode === "parent-child") {
        setParentChildResult(await request<ParentChildResult>(`/api/knowledge-bases/${baseId}/parent-child-comparison`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ question: question.trim(), top_k: topK, profile_id: profileId,
            product: product || null, product_version: version || null, cross_encoder: includeModel,
            rerank_heading: rerankHeading, include_candidates: true }),
        }));
        return;
      }
      if (rewriteEnabled) {
        setRewriteTrace(await request<RewriteTrace>(`/api/knowledge-bases/${baseId}/query-rewrite-comparison`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ question: question.trim(), top_k: topK, strategy: rewriteStrategy,
            product: product || null, product_version: version || null, cross_encoder: includeModel,
            case_id: rewriteStrategy === "original" ? null : caseId.trim() || null }),
        }));
        return;
      }
      setResult(await request<Comparison>(`/api/knowledge-bases/${baseId}/retrieval-comparison`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: question.trim(), top_k: topK,
          product: product || null, product_version: version || null,
          cross_encoder: includeModel, include_candidates: true }),
      }));
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function exportTrace() {
    const blob = new Blob([JSON.stringify(packingTrace ?? parentChildResult ?? rewriteTrace ?? result, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "devflow-retrieval-trace.json";
    anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return <main className="workspace">
    <header className="workspace-header"><a href="/">← DevFlow RAG</a><a href="/knowledge">知识库</a></header>
    <div className="workspace-intro"><h1>检索实验室</h1><p>在同一个知识库里比较语义检索、关键词检索与融合结果。</p></div>
    <form className="panel retrieval-lab-form" onSubmit={compare}>
      <div className="retrieval-lab-controls">
        <label>知识库<select value={baseId} onChange={(event) => {
          setBaseId(event.target.value); setFacets([]); setProduct(""); setVersion(""); setCaseId(""); setProfileId(""); setProfiles([]);
        }} disabled={busy || !bases.length}>
          {!bases.length && <option value="">{loaded ? "无可用知识库" : "正在加载"}</option>}
          {bases.map((base) => <option key={base.id} value={base.id}>{base.name}</option>)}
        </select></label>
        <label>每种策略展示<select value={topK} onChange={(event) => setTopK(Number(event.target.value))} disabled={busy}>
          <option value={3}>3 条</option><option value={5}>5 条</option><option value={10}>10 条</option>
        </select></label>
      </div>
      <div className="retrieval-lab-controls">
        <label>产品<select value={product} disabled={busy || !products.length} onChange={(event) => {
          setProduct(event.target.value); setVersion("");
        }}>
          <option value="">根据问题自动选择</option>
          {products.map((name) => <option key={name}>{name}</option>)}
        </select></label>
        <label>版本<select value={version} disabled={busy || !versions.length} onChange={(event) => setVersion(event.target.value)}>
          <option value="">所有版本</option>
          {versions.map((name) => <option key={name}>{name}</option>)}
        </select></label>
      </div>
      <div className="retrieval-lab-controls">
        <label>检索索引<select value={indexMode} disabled={busy} onChange={event => {
          setIndexMode(event.target.value as "flat" | "parent-child"); setError("");
        }}>
          <option value="flat">Flat</option><option value="parent-child">Parent-Child</option>
        </select></label>
        {indexMode === "parent-child" && <label>分块配置<select value={profileId} disabled={busy || !profiles.length}
          onChange={event => setProfileId(event.target.value)}>
          {!profiles.length && <option value="">暂无就绪索引</option>}
          {profiles.map(profile => <option key={profile.id} value={profile.id}>{profile.name} · {profile.config.documents.length
            ? `试构建 ${profile.config.documents.length} 篇` : "全库"} · 子目标 {profile.config.child_target} 字符</option>)}
        </select></label>}
      </div>
      <label>问题<input value={question} onChange={(event) => setQuestion(event.target.value)} disabled={busy}
        maxLength={2000} placeholder="例如 kubectl rollout status 怎么用？" /></label>
      <label style={{display: "flex", alignItems: "center"}}><input type="checkbox" style={{width: "auto"}}
        checked={includeModel} disabled={busy} onChange={(event) => setIncludeModel(event.target.checked)} /> 运行本地 Cross-Encoder 精排</label>
      {indexMode === "parent-child" && includeModel && <label><input type="checkbox" style={{ width: "auto" }}
        checked={rerankHeading} disabled={busy} onChange={event => setRerankHeading(event.target.checked)} /> 精排输入附加章节标题</label>}
      {indexMode === "parent-child" && <div className="retrieval-lab-controls">
        <label>证据问答模式<select value={packingMode} disabled={busy}
          onChange={event => setPackingMode(event.target.value as PackingMode | "off")}>
          <option value="off">仅比较检索</option><option value="child">Child-only</option>
          <option value="parent">Parent Expansion</option><option value="packed">Evidence Packing</option>
        </select></label>
        {packingMode !== "off" && <label>证据 Token 上限（保守估算）
          <input type="number" min={128} max={7500} step={1} required value={packingBudget || ""}
            onChange={event => setPackingBudget(Number(event.target.value))} disabled={busy} />
        </label>}
        {packingMode !== "off" && <label><input type="checkbox" style={{ width: "auto" }}
          checked={packingRewrite} disabled={busy} onChange={event => setPackingRewrite(event.target.checked)} /> 在子块检索前启用 Query Rewrite</label>}
      </div>}
      {indexMode === "flat" && <label style={{display: "flex", alignItems: "center"}}><input type="checkbox" style={{width: "auto"}}
        checked={rewriteEnabled} disabled={busy} onChange={(event) => setRewriteEnabled(event.target.checked)} /> 启用 Query Rewrite 实验</label>}
      {indexMode === "flat" && rewriteEnabled && <div className="retrieval-lab-controls">
        <label>查询策略<select value={rewriteStrategy} disabled={busy}
          onChange={(event) => setRewriteStrategy(event.target.value as RewriteStrategy)}>
          {Object.entries(strategyLabels).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
        </select></label>
        {rewriteStrategy !== "original" && <label>关联诊断案例 ID（选填）
          <input value={caseId} onChange={(event) => setCaseId(event.target.value)} maxLength={36} disabled={busy}
            placeholder="仅用于解析同一知识库的会话指代" />
        </label>}
      </div>}
      <button type="submit" disabled={busy || !baseId || question.trim().length < 2 || (indexMode === "parent-child" && !profileId)}>{busy ? "运行中…" : indexMode === "parent-child" && packingMode !== "off" ? "执行证据问答" : "比较检索结果"}</button>
    </form>
    {error && <div className="notice error" role="alert">{error}</div>}
    {packingTrace && <section aria-label="证据组装实验结果">
      <button className="retrieval-lab-export" type="button" onClick={exportTrace}>下载本次检索记录</button>
      <PackedResults trace={packingTrace} />
    </section>}
    {parentChildResult && <section aria-label="父子索引实验结果">
      <button className="retrieval-lab-export" type="button" onClick={exportTrace}>下载本次检索记录</button>
      <HierarchyResults trace={parentChildResult} />
    </section>}
    {rewriteTrace && <section className="panel" aria-label="查询改写实验结果">
      <h2>查询改写实验结果</h2>
      <p>原始查询　{rewriteTrace.rewrite.original_query}</p>
      <p style={{ whiteSpace: "pre-wrap" }}>实际改写　{rewriteTrace.rewrite.rewritten_query ?? "沿用原查询"}</p>
      <p>请求策略 {strategyLabels[rewriteTrace.requested_strategy]} · 实际策略 {strategyLabels[rewriteTrace.effective_strategy]}
        {" · 校验 "}{rewriteTrace.rewrite.validation_status}</p>
      {rewriteTrace.rewrite.fallback_reason && <p role="status">使用原查询 · {rewriteTrace.rewrite.fallback_reason}</p>}
      <p className="hint">改写 {rewriteTrace.rewrite.elapsed_ms} ms · 实际用量 输入 {rewriteTrace.rewrite.input_tokens ?? "—"}
        {" / 输出 "}{rewriteTrace.rewrite.output_tokens ?? "—"} Token
        {rewriteTrace.rewrite.input_tokens_estimate !== undefined && ` · 输入预算估算 ${rewriteTrace.rewrite.input_tokens_estimate}`}
        {" · 模型调用 "}{rewriteTrace.rewrite.calls} 次</p>
      <p className="hint">总耗时 {rewriteTrace.total_elapsed_ms} ms · Dense {rewriteTrace.dense_attempts} 次 · BM25 {rewriteTrace.bm25_attempts} 次
        {" · 每阶段候选上限 "}{rewriteTrace.config.candidate_limit}</p>
      <button className="retrieval-lab-export" type="button" onClick={exportTrace}>下载本次检索记录</button>
      {Object.entries(rewriteTrace.branches).map(([key, branch]) => <div key={key}>
        <RewriteHits title={`${strategyLabels[key as "original" | "rewrite"]} · Dense 召回`} hits={branch.dense} />
        <RewriteHits title={`${strategyLabels[key as "original" | "rewrite"]} · BM25 召回`} hits={branch.bm25} />
      </div>)}
      {Object.entries(rewriteTrace.paths).map(([key, path]) => <div key={key}>
        <RewriteHits title="Dense 路径最终排名" hits={path.dense.hits} />
        <RewriteHits title={key === "union" ? "联合候选 · RRF" : "融合候选 · RRF"} hits={path.rrf} />
        {path.hybrid_cross_encoder && <>
          <p className="hint">精排 {path.hybrid_cross_encoder.elapsed_ms} ms {path.hybrid_cross_encoder.model.executed
            ? "· 模型已执行" : `· ${path.hybrid_cross_encoder.model.reason ?? "无候选或已回退"}`}</p>
          <RewriteHits title="Hybrid 路径最终排名" hits={path.hybrid_cross_encoder.hits} />
        </>}
      </div>)}
    </section>}
    {result && <section aria-label="检索结果">
      <p className="hint">“{result.question}” · 检索范围 {result.corpus_chunks} 个片段 · 每路最多取 {result.config.candidate_limit} 个候选参与融合。各策略的分数使用不同尺度。</p>
      <p className="hint">产品 {result.filters.product ?? "自动"} · 版本 {result.filters.product_version ?? "全部"} · 本次总耗时 {result.total_elapsed_ms.toFixed(1)} ms</p>
      <button className="retrieval-lab-export" type="button" onClick={exportTrace}>下载本次检索记录</button>
      <div className="retrieval-lab-results">
        {strategies.map(({ key, name, description }) => {
          const stage = result.stages[key];
          if (!stage) return null;
          return <section className="panel" key={key}>
            <h2>{name}</h2><p className="hint">{description} · {stage.elapsed_ms.toFixed(1)} ms</p>
            <p className="hint">候选池 {stage.candidate_count} 条{stage.input_candidate_count !== undefined &&
              ` / 初始 ${stage.input_candidate_count} 条`} · 模式 {stage.effective_mode ?? "未执行"} · 路径 {stage.total_ms.toFixed(1)} ms</p>
            {stage.model && <p className="hint">{stage.model.model} @ {stage.model.revision.slice(0, 12)}
              {stage.rerank_executed && ` · 推理 ${stage.model.inference_ms} ms · 截断 ${stage.model.truncated ?? 0} 对`}</p>}
            {stage.degradation_reason && <p className="notice error">模型未精排：{stage.degradation_reason}</p>}
            {!stage.hits.length && <p>没有检索结果。</p>}
            <ol>{stage.hits.map((hit) => <li key={hit.chunk_id}>
              <strong>{hit.filename}</strong>
              <small>第 {hit.rank} 位 · {hit.score.toFixed(4)}{hit.page ? ` · 第 ${hit.page} 页` : ""}</small>
              {(key === "rrf" || key === "guarded_rrf") && <small>Dense 第 {hit.dense_rank ?? "—"} 位 · BM25 第 {hit.bm25_rank ?? "—"} 位</small>}
              {key === "guarded_rrf" && <small>{hit.protected ? "保留 Dense 排名" : "按融合排名补充"}</small>}
              {key === "rerank" && <small>重排前第 {hit.rrf_rank} 位</small>}
              {stage.model && <small>精排前 {hit.pre_rerank_rank ?? "—"} · 精排后 {hit.rerank_rank ?? "—"}</small>}
              {stage.model && <small>Dense {hit.dense_rank ?? "—"} / {hit.dense_score?.toFixed(4) ?? "—"} · BM25 {hit.bm25_rank ?? "—"} / {hit.bm25_score?.toFixed(4) ?? "—"} · RRF {hit.rrf_rank ?? "—"} / {hit.rrf_score?.toFixed(4) ?? "—"}</small>}
              {hit.product_version && <small>版本 {hit.product_version}</small>}
              {hit.heading && <small>{hit.heading}</small>}
              {hit.source_start !== null && <small>原文字符 {hit.source_start}–{hit.source_end}</small>}
              <details><summary>查看证据片段</summary><blockquote>{hit.excerpt}</blockquote></details>
              {hit.source_url && /^https?:\/\//i.test(hit.source_url) &&
                <a href={hit.source_url} target="_blank" rel="noreferrer">打开来源 ↗</a>}
            </li>)}</ol>
          </section>;
        })}
      </div>
    </section>}
  </main>;
}
