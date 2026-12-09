import { HealthStatus } from "../components/health-status";

const features = [
  { id: "knowledge", number: "01", title: "知识库", description: "导入 Markdown 或 PDF，检索文档证据并查看引用回答。", milestone: "M1", path: "/knowledge" },
  { id: "diagnosis", number: "02", title: "故障诊断", description: "结合故障描述和文档证据，整理候选原因与人工排查步骤。", milestone: "M3", path: "/diagnosis" },
  { id: "playground", number: "03", title: "检索实验室", description: "对比检索候选、引用与耗时，定位检索质量问题。", milestone: "M2", path: "/playground" },
];

export default function Home() {
  return <div className="site-shell">
    <header className="site-header"><a className="brand" href="#top"><span className="brand-mark">D<span>.</span></span><span>DevFlow <b>RAG</b></span></a><nav aria-label="主导航"><a href="/knowledge">知识库</a><a href="/knowledge/test">M1 验收台</a><a href="/diagnosis">故障诊断</a><a href="/playground">检索实验室</a></nav><HealthStatus /></header>
    <main id="top">
      <section className="hero"><div className="eyebrow"><span className="eyebrow-line" /> ENGINEERING INTELLIGENCE / M3</div><h1>让每一次故障排查<br /><em>都有据可循。</em></h1><p>面向开发与运维工程师的技术知识检索平台。从可信文档出发，逐步构建可追溯的故障诊断工作流。</p><a className="hero-link" href="#modules">探索功能模块 <span aria-hidden="true">↗</span></a><div className="hero-aside">当前阶段 <strong>M3 · 故障诊断首版</strong><span>知识库、检索实验室与故障诊断已开放</span></div></section>
      <section id="modules" className="modules"><div className="section-head"><div><span className="section-kicker">PLATFORM MODULES</span><h2>从知识到判断</h2></div><p>从文档检索到故障排查。</p></div><div className="feature-grid">{features.map((feature) => <article className="feature-card" id={feature.id} key={feature.id}><div className="card-top"><span>{feature.number} / 03</span><span className="badge">{feature.path ? "已开放" : `规划中 · ${feature.milestone}`}</span></div><div className="card-icon" aria-hidden="true">{feature.number === "01" ? "▤" : feature.number === "02" ? "◇" : "⌁"}</div><h3>{feature.title}</h3><p>{feature.description}</p><div className="card-foot">{feature.path ? <a href={feature.path}>进入{feature.title} ↗</a> : "尚未开放"}</div></article>)}</div></section>
    </main><footer><span>DevFlow RAG</span><span>技术故障知识检索与智能诊断平台 · M3 开发中</span></footer>
  </div>;
}
