"""Run controlled M3 diagnosis cases against the local development API."""

import argparse
import hashlib
import json
from datetime import datetime, timezone
from time import perf_counter
from urllib.parse import urlencode
from urllib.request import urlopen

from evaluate_m1 import API, ROOT, check_corpus, post
from devflow_rag.core.config import get_settings

CASES = ROOT / "datasets/m3-controlled-cases.jsonl"
MANIFEST = ROOT / "datasets/m1-corpus-manifest.json"


def source_matches(hit: dict) -> bool:
    start, end = hit["source_start"], hit["source_end"]
    if start is None or end is None or not 0 <= start < end:
        return False
    page = "?" + urlencode({"page": hit["page"]}) if hit["page"] is not None else ""
    with urlopen(f"{API}/api/documents/{hit['document_id']}/text{page}", timeout=30) as response:
        source = json.load(response)
    return (source["sha256"] == hit["sha256"] and source["page"] == hit["page"]
            and end <= len(source["text"]) and source["text"][start:end] == hit["excerpt"])


def assess(case: dict, report: dict) -> list[str]:
    issues = []
    signals = {item["symptom"]: item["line"] for item in report["observed_signals"]}
    expected = case["evidence"]
    hypotheses = {item["symptom"]: item for item in report["hypotheses"]}
    citations = {item["number"]: item for item in report["evidence"]}
    missing = set(case["signals"]) - set(expected)
    prompts = {item["symptom"] for item in report["follow_up"] if item["request"].strip()}
    if signals != case["signals"] or len(signals) != len(report["observed_signals"]):
        issues.append("信号或行号不匹配")
    status = "hypotheses_found" if expected else "insufficient_evidence"
    if report["status"] != status or set(hypotheses) != set(expected):
        issues.append("候选原因或证据不足状态不匹配")
    if set(report["without_evidence"]) != missing or prompts != (missing if signals else {None}):
        issues.append("补充信息建议不匹配")
    if set(citations) != {item["evidence_number"] for item in hypotheses.values()}:
        issues.append("报告存在未引用或不存在的证据")
    for symptom, filenames in expected.items():
        hypothesis = hypotheses.get(symptom)
        hit = citations.get(hypothesis["evidence_number"]) if hypothesis else None
        if not hit or hit["filename"] not in filenames or not source_matches(hit):
            issues.append(f"{symptom} 的引用与固定原件不匹配")
    return issues


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-id", type=int, default=1)
    args = parser.parse_args()
    cases_bytes = CASES.read_bytes()
    cases = [json.loads(line) for line in cases_bytes.splitlines() if line.strip()]
    manifest = json.loads(MANIFEST.read_bytes())
    model = get_settings().embedding_model
    documents = check_corpus(args.base_id, model, manifest, indexed_only=True)
    rows = []
    for case in cases:
        started = perf_counter()
        report = post(f"/api/knowledge-bases/{args.base_id}/diagnosis", {"observation": case["observation"]})
        elapsed = round((perf_counter() - started) * 1000, 2)
        issues = assess(case, report)
        rows.append({"id": case["id"], "elapsed_ms": elapsed, "issues": issues, "report": report})
    if documents != check_corpus(args.base_id, model, manifest, indexed_only=True):
        raise SystemExit("运行期间知识库发生变化")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = ROOT / "data/evaluation-runs" / f"m3-controlled-{stamp}"
    output.mkdir(parents=True)
    passed = sum(not row["issues"] for row in rows)
    sections = ["# M3 受控诊断回归", "", f"通过 {passed}/{len(rows)}。知识库 {args.base_id}，Embedding `{model}`。",
                f"样例 SHA-256 `{hashlib.sha256(cases_bytes).hexdigest()}`。",
                "输入为合成样例。此报告验证固定场景的行为，不能衡量生产故障诊断准确率。",
                "", "| 案例 | 结果 | API 耗时 ms |", "|---|---|---:|"]
    for row in rows:
        sections.append(f"| {row['id']} | {'；'.join(row['issues']) or '通过'} | {row['elapsed_ms']:.2f} |")
    (output / "report.md").write_text("\n".join(sections) + "\n", encoding="utf-8")
    (output / "results.jsonl").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    print(output)
    if passed != len(rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
