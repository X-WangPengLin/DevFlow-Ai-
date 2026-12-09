"""Offline mechanical audit and append-only human decisions for the M1 development set.

Audit and review are offline. The admitted baseline runs in a separate process.
"""

import argparse
import csv
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from pypdf import PdfReader


ROOT = Path(__file__).resolve().parents[4]
QUEUE = ROOT / "datasets/m1-review-queue.csv"
CANDIDATES = ROOT / "datasets/m1-candidate-questions.jsonl"
MANIFEST = ROOT / "datasets/m1-corpus-manifest.json"
EVENTS = ROOT / "data/m1-candidate-review-events.jsonl"
REPORT = ROOT / "docs/15-m1-candidate-audit.md"
ANSWERS = ROOT / "datasets/m1-review-answer-guide.json"
REVIEWED_EXPORT = ROOT / "data/m1-reviewed-development-set.jsonl"
SIMPLE_REPORT = ROOT / "data/m1-human-review-summary.md"
BASELINE_STATUS = ROOT / "data/m1-development-baseline-status.json"
PRIOR_REVIEW = ROOT / "docs/10-m1-final-question-review.md"
# Historical development diagnosis from docs/09-m1-revised-review.md, not a fresh query.
HISTORICAL_MISSES = {"M1-033": 14, "M1-034": 16, "M1-036": 8,
                     "M1-037": 8, "M1-038": 11, "M1-049": 7}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def version(row: dict, answer: str | None = None) -> str:
    fields = ("id", "question", "answerable", "filename", "source_url", "source_sha256",
              "page", "source_start", "source_end", "evidence")
    content = {key: row.get(key, "") for key in fields}
    if answer is not None:
        content["reference_answer"] = answer
    return digest(json.dumps(content, ensure_ascii=False, sort_keys=True).encode())


def dataset_version(rows: list[dict]) -> str:
    """Exclude mutable legacy review columns but bind all labels and the corpus."""
    return digest(json.dumps({"questions": [version(row) for row in rows],
                              "manifest": digest(MANIFEST.read_bytes()),
                              "answers": digest(ANSWERS.read_bytes()),
                              "candidates": digest(CANDIDATES.read_bytes())}, sort_keys=True).encode())


def load() -> tuple[list[dict], list[dict], list[dict]]:
    with QUEUE.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    candidates = [json.loads(line) for line in CANDIDATES.read_text().splitlines() if line.strip()]
    manifest = json.loads(MANIFEST.read_text())
    if len(rows) != 50 or len(candidates) != 50 or len({r["id"] for r in rows}) != 50:
        raise ValueError("Expected 50 unique CSV and 50 JSONL questions")
    return rows, candidates, manifest


def source_path(filename: str) -> Path | None:
    if not filename or Path(filename).name != filename:
        return None
    return next((path for path in (ROOT / "data/samples" / filename,
                                  ROOT / "data/samples/pinned" / filename) if path.is_file()), None)


def prior_rationales() -> dict[str, tuple[str, str, str]]:
    """For reviewer context only; old recommendations never become approvals."""
    notes = {}
    if PRIOR_REVIEW.exists():
        for line in PRIOR_REVIEW.read_text().splitlines():
            parts = [part.strip() for part in line.split("|")]
            if len(parts) >= 7 and re.fullmatch(r"M1-\d{3}", parts[1]):
                notes[parts[1]] = (parts[2], parts[4], parts[5])
    return notes


def audit() -> list[dict]:
    rows, candidates, manifest = load()
    answer_guide = json.loads(ANSWERS.read_text())
    prior = prior_rationales()
    originals = {item["filename"]: item for item in manifest}
    corpus_errors = []
    for item in manifest:
        path = source_path(item["filename"])
        if path is None:
            corpus_errors.append(f"语料原件缺失：{item['filename']}")
        else:
            raw = path.read_bytes()
            if len(raw) != item["bytes"] or digest(raw) != item["sha256"]:
                corpus_errors.append(f"语料原件哈希/大小不符：{item['filename']}")
    repeated = Counter(row["question"].strip() for row in rows)
    results = []
    for row, candidate in zip(rows, candidates):
        errors, warnings = [], []
        question = row["question"].strip()
        if not isinstance(answer_guide.get(row["id"]), str) or not answer_guide[row["id"]].strip():
            errors.append("参考答案缺失")
        previous = prior.get(row["id"])
        compatible = bool(previous and previous[0] == row["question"] and
                          (not row["filename"] or row["filename"] in previous[1]) and
                          (not row["source_start"] or f"[{row['source_start']},{row['source_end']})" in previous[1]))
        if not compatible:
            warnings.append("题目或证据范围与既有语义复核不一致；参考答案需重新核对")
        positive = row["answerable"] == "true"
        if row["answerable"] not in {"true", "false"}:
            errors.append("可回答标签不是 true/false")
        if not question or len(question) < 8 or not question.endswith(("？", "?")):
            errors.append("问题格式异常：需完整疑问句")
        if repeated[question] > 1:
            warnings.append("问题文本重复，需判断语义是否重复")
        if (candidate.get("question") != row["question"] or
                bool(candidate.get("answerable")) != positive or
                (candidate.get("filename") or "") != row["filename"] or
                (candidate.get("evidence") or "") != row["evidence"]):
            errors.append("CSV 与候选 JSONL 不一致")
        excerpt, context = "", ""
        if positive:
            item = originals.get(row["filename"])
            path = source_path(row["filename"])
            if not item or not path:
                errors.append("清单或本地原件缺失")
            else:
                raw = path.read_bytes()
                actual = digest(raw)
                if actual != item["sha256"] or actual != row["source_sha256"] or len(raw) != item["bytes"]:
                    errors.append("原件 SHA-256 或字节数与清单/题目不符")
                if row["source_url"] != item["source_url"]:
                    errors.append("来源 URL 与语料清单不一致")
                try:
                    if path.suffix.lower() == ".pdf":
                        pages = PdfReader(path).pages
                        page = int(row["page"])
                        if not 1 <= page <= len(pages):
                            raise ValueError("PDF 页号越界")
                        text = pages[page - 1].extract_text() or ""
                    else:
                        if row["page"]:
                            raise ValueError("Markdown 不应有 PDF 页号")
                        text = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
                    start, end = int(row["source_start"]), int(row["source_end"])
                    if not (0 <= start < end <= len(text)):
                        raise ValueError("字符范围越界")
                    excerpt = text[start:end]
                    context = text[max(0, start - 180):min(len(text), end + 180)]
                    if excerpt != row["evidence"]:
                        errors.append("指定证据与原文字符范围不完全一致")
                    if not excerpt.strip():
                        errors.append("指定证据为空")
                except (ValueError, UnicodeError) as exc:
                    errors.append(str(exc))
            if len(row["evidence"].strip()) < 50:
                warnings.append("证据较短，人工确认上下文能否支持完整答案")
            if re.search(r"(?:不|不会|无|没有|默认|仅|只|必须|第一个|18|Plus|1\.36)", question):
                warnings.append("人工核对否定、默认值、范围或版本限定")
            if row["id"] in {"M1-016", "M1-030", "M1-049"}:
                warnings.append("答案依赖条件或示例语境，需核对证据前后文")
        else:
            if any(row[key] for key in ("filename", "source_sha256", "page", "source_start", "source_end", "evidence")):
                errors.append("负例不应附带正例证据")
            warnings.append("负例无法由局部机械检查证明；人工核对全部 28 份固定语料")
            errors.extend(corpus_errors)
        rank = HISTORICAL_MISSES.get(row["id"])
        if rank:
            warnings.append(f"历史 Dense Top-5 漏召回；当时 Top-50 首次命中第 {rank} 位，保留困难题")
        suggestion = "needs_revision" if errors else "manual_check" if warnings else "ready_for_human"
        priority = 0 if errors else 1 if rank else 2 if warnings else 3
        results.append({"row": row, "errors": errors, "warnings": warnings,
                        "suggestion": suggestion, "priority": priority,
                        "excerpt": excerpt, "context": context, "historical_rank": rank,
                        "semantic_note": previous[2] if compatible else "参考答案需人工与原文核对",
                        "version": version(row, answer_guide.get(row["id"]))})
    return sorted(results, key=lambda r: (r["priority"], r["row"]["id"]))


def _event_hash(event: dict) -> str:
    return digest(json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())


def _read_events(handle) -> list[dict]:
    handle.seek(0)
    data = handle.read()
    if data and not data.endswith("\n"):
        raise ValueError("审核日志末行不完整")
    events, previous = [], "0" * 64
    for number, line in enumerate(data.splitlines(), 1):
        event = json.loads(line)
        recorded = event.pop("event_hash")
        if event["sequence"] != number or event["previous_hash"] != previous or _event_hash(event) != recorded:
            raise ValueError(f"审核日志第 {number} 条校验失败")
        event["event_hash"] = recorded
        events.append(event)
        previous = recorded
    return events


def read_review_events() -> list[dict]:
    try:
        handle = EVENTS.open(encoding="utf-8")
    except FileNotFoundError:
        return []
    with handle:
        fcntl.flock(handle, fcntl.LOCK_SH)
        return _read_events(handle)


def review(question_id: str, decision: str, actor: str, source: str, reason: str, expected_version: str) -> dict:
    if decision not in {"approve", "reject", "needs_revision"} or not actor.strip() or not source.strip() or not reason.strip():
        raise ValueError("需填写有效决定、真实审核人、审核来源和理由")
    item = next((r for r in audit() if r["row"]["id"] == question_id), None)
    if item is None or expected_version != item["version"]:
        raise ValueError("题目不存在或版本已变化，请重新生成报告")
    if decision == "approve" and item["errors"]:
        raise ValueError("机械核验失败的题目不能批准")
    rows, _, _ = load()
    EVENTS.parent.mkdir(parents=True, exist_ok=True)
    with EVENTS.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            events = _read_events(handle)
            event = {"sequence": len(events) + 1, "question_id": question_id,
                     "question_version": item["version"], "decision": decision,
                     "dataset_version": dataset_version(rows),
                     "actor": actor.strip(), "source": source.strip(), "reason": reason.strip(),
                     "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     "previous_hash": events[-1]["event_hash"] if events else "0" * 64}
            event["event_hash"] = _event_hash(event)
            handle.seek(0, os.SEEK_END)
            handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
            return event
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def admitted() -> list[dict]:
    checks = audit()
    rows, _, _ = load()
    current_dataset = dataset_version(rows)
    events = read_review_events()
    if not events:
        raise ValueError("没有人工审核记录，正式基线禁止执行")
    latest = {event["question_id"]: event for event in events}
    selected = [item["row"] for item in checks if not item["errors"] and
                (event := latest.get(item["row"]["id"])) and
                event["question_version"] == item["version"] and
                event.get("dataset_version") == current_dataset and event["decision"] == "approve"]
    if len(selected) != 50 or Counter(r["answerable"] for r in selected) != {"true": 48, "false": 2}:
        raise ValueError(f"正式开发集基线要求 50 道当前版本人工批准题（48 正、2 负）；当前 {len(selected)} 道")
    return selected


def review_items() -> dict:
    checks = audit()
    answers = json.loads(ANSWERS.read_text())
    if set(answers) != {item["row"]["id"] for item in checks}:
        raise ValueError("参考答案与 50 道题不对应")
    events = read_review_events()
    rows, _, _ = load()
    current_dataset = dataset_version(rows)
    latest = {event["question_id"]: event for event in events}
    items = []
    for item in checks:
        row = item["row"]
        event = latest.get(row["id"])
        current = bool(event and event["question_version"] == item["version"] and
                       event.get("dataset_version") == current_dataset)
        reviewer_note = item["semantic_note"].replace("低排名属检索问题", "该题较难被当前检索找到")
        plain_warnings = [warning for warning in item["warnings"] if not warning.startswith("历史 Dense Top-5")]
        items.append({"id": row["id"], "question": row["question"], "answer": answers[row["id"]],
                      "source": row["filename"] or "当前 28 份官方语料", "source_url": row["source_url"],
                      "evidence": item["excerpt"], "context": item["context"],
                      "conclusion": "；".join(item["errors"] or ["原件与证据位置核对通过", reviewer_note, *plain_warnings]),
                      "mechanical_ok": not item["errors"], "historical_rank": item["historical_rank"],
                      "version": item["version"], "priority": item["priority"],
                      "decision": event["decision"] if current else None,
                      "reviewed_at": event["reviewed_at"] if current else None})
    return {"items": items, "completed": sum(item["decision"] is not None for item in items),
            "approved": sum(item["decision"] == "approve" for item in items),
            "dataset_version": current_dataset}


def _write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def write_simple_report(state: dict | None = None) -> Path:
    if state is None:
        state = review_items()
    counts = Counter(item["decision"] or "pending" for item in state["items"])
    lines = ["# M1 题目人工审核进度", "", f"已审核 {state['completed']}/50；通过 {counts['approve']}；不通过 {counts['reject']}；需要修改 {counts['needs_revision']}；未审 {counts['pending']}。", "",
             "自动检查是辅助提示，只有真实审核人点击通过才计入已通过。", "", "| 题号 | 人工决定 | 自动检查提示 |", "|---|---|---|"]
    for item in state["items"]:
        lines.append(f"| {item['id']} | {item['decision'] or '未审'} | {item['conclusion'].replace('|', '¦')} |")
    _write_atomic(SIMPLE_REPORT, "\n".join(lines) + "\n")
    return SIMPLE_REPORT


def export_reviewed() -> Path:
    rows = admitted()
    answers = json.loads(ANSWERS.read_text())
    state = review_items()
    data = [{**row, "reference_answer": answers[row["id"]],
             "human_approved": True, "review_status": "approved",
             "question_version": version(row, answers[row["id"]]), "dataset_version": state["dataset_version"]}
            for row in rows]
    _write_atomic(REVIEWED_EXPORT, "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in data))
    return REVIEWED_EXPORT


def baseline_status() -> dict:
    if not BASELINE_STATUS.exists():
        return {"state": "waiting_for_review"}
    status = json.loads(BASELINE_STATUS.read_text())
    rows, _, _ = load()
    if status.get("dataset_version") != dataset_version(rows):
        return {"state": "waiting_for_review"}
    if status.get("state") == "running":
        with BASELINE_STATUS.with_suffix(".lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return status
            # Re-read under the lock in case the worker just published its result.
            status = json.loads(BASELINE_STATUS.read_text())
            if status.get("state") == "running":
                return {**status, "state": "failed", "reason": "上次评测中断，可以重新生成报告"}
    if status.get("state") == "complete":
        try:
            admitted()
        except ValueError:
            return {"state": "waiting_for_review"}
        if not all(isinstance(status.get(key), str) and Path(status[key]).is_file()
                   for key in ("report", "results")):
            return {**status, "state": "failed", "reason": "评测文件缺失，可以重新生成报告"}
    return status


def run_baseline() -> None:
    """Run at most one background evaluation per local workspace."""
    BASELINE_STATUS.parent.mkdir(parents=True, exist_ok=True)
    with BASELINE_STATUS.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        frozen_version = None
        try:
            rows, _, _ = load()
            frozen_version = dataset_version(rows)
            if baseline_status().get("state") == "complete":
                return
            admitted()
            _write_atomic(BASELINE_STATUS, json.dumps({"state": "running", "dataset_version": frozen_version}))
            completed = subprocess.run([sys.executable, str(ROOT / "services/api/evaluate_m1.py"), "1", "--reviewed"],
                                       cwd=ROOT / "services/api", capture_output=True, text=True,
                                       timeout=1800, pass_fds=(lock.fileno(),))
            if completed.returncode:
                raise RuntimeError(completed.stderr.strip() or completed.stdout.strip() or "评测脚本失败")
            lines = completed.stdout.splitlines()
            final = json.loads(lines[-1]) if lines else {}
            if not isinstance(final, dict) or not all(
                isinstance(final.get(key), str) and Path(final[key]).is_file() for key in ("report", "results")
            ):
                raise ValueError("评测结束，但报告或逐题结果文件缺失")
            _write_atomic(BASELINE_STATUS, json.dumps({**final, "state": "complete", "dataset_version": frozen_version}, ensure_ascii=False))
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            _write_atomic(BASELINE_STATUS, json.dumps({"state": "failed", "dataset_version": frozen_version,
                                                       "reason": str(exc)}, ensure_ascii=False))


def write_report() -> None:
    checks = audit()
    earlier = prior_rationales()
    lines = ["# M1 50 题自动审核辅助报告", "",
             "> 自动建议不是人工批准。此报告不调用 Dense 或生成模型；证据语义仍须人工判断。",
             "", "## 摘要", "",
             f"- 题数：{len(checks)}；机械失败：{sum(bool(x['errors']) for x in checks)}；待人工重点核对：{sum(bool(x['warnings']) for x in checks)}。语料清单 28 份原件由程序逐一核验。",
             "- 历史 Top-5 漏召回 6 题的排名引用 `docs/09-m1-revised-review.md`，未重新查询。",
             "- 当前报告按机械失败、历史漏召回、其他需核对、普通题的顺序排列。", "",
             "| 题号 | 建议 | 原件/位置 | 历史 Top-50 排名 | 问题 |", "|---|---|---|---:|---|"]
    for item in checks:
        r = item["row"]
        position = (f"{r['filename']} p.{r['page']} [{r['source_start']},{r['source_end']})"
                    if r["page"] else f"{r['filename']} [{r['source_start']},{r['source_end']})"
                    if r["filename"] else "全 28 份语料；无指定证据")
        lines.append(f"| {r['id']} | {item['suggestion']} | {position} | {item['historical_rank'] or '—'} | {r['question'].replace('|', '¦')} |")
    lines.extend(["", "## 逐题证据与自动建议", ""])
    for item in checks:
        r = item["row"]
        prior = earlier.get(r["id"])
        compatible = bool(prior and prior[0] == r["question"] and
                          (not r["filename"] or r["filename"] in prior[1]) and
                          (not r["source_start"] or
                           f"[{r['source_start']},{r['source_end']})" in prior[1]))
        lines.extend([f"### {r['id']} · {r['question']}", "",
                      f"- 标注：{'正例' if r['answerable'] == 'true' else '负例'}；自动建议：`{item['suggestion']}`；题目版本：`{item['version']}`。",
                      f"- 来源：`{r['filename'] or '当前 28 份语料整体'}`；URL：{r['source_url'] or '无'}；SHA-256：`{r['source_sha256'] or '无'}`。",
                      f"- 页码：{r['page'] or '不适用'}；字符范围：[{r['source_start'] or '—'},{r['source_end'] or '—'})。",
                      f"- 机械检查：{'；'.join(item['errors']) if item['errors'] else '原件、清单、位置、CSV/JSONL 和问题格式通过'}。",
                      f"- 人工核对提示：{'；'.join(item['warnings']) if item['warnings'] else '检查证据是否直接支持完整答案，留意上下文'}。",
                      f"- 既有逐题语义复核理由（仅当题目与范围仍一致，供交叉核对）：{prior[2] if compatible else '无对应的当前版本记录；须直接审原文'}",
                      "- 指定证据（原文）：", "", "````text", item["excerpt"] or "（负例无指定证据）", "````", "",
                      "- 原件上下文：", "", "````text", item["context"] or "（负例须人工检查完整语料）", "````", ""])
    lines.extend(["## 人工审核与准入", "",
                  "普通审核请打开 `http://localhost:3000/knowledge/review`，填写一次真实姓名后逐题选择“通过 / 不通过 / 需要修改”。页面立即保存并显示进度；参考答案是待确认的展示资料，不是自动批准。命令行备用入口：在 `services/api` 执行 `uv run python m1_candidate_audit.py review M1-001 approve --actor '真实姓名' --source '原件人工核对' --reason '具体依据' --version <报告中的题目版本>`。日志追加到 Git 忽略的 `data/m1-candidate-review-events.jsonl`，记录 UTC 时间并用哈希链检测静默覆盖。",
                  "", "`uv run python m1_candidate_audit.py gate` 只检查准入，不运行检索。正式开发集 Dense 基线需当前版本 50 道题均获真实人工批准，含 48 正例和 2 负例，且机械检查全部通过。此 50 题曾参与开发调试，不能当独立锁定测试集。", ""])
    REPORT.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("report")
    sub.add_parser("gate")
    decide = sub.add_parser("review")
    decide.add_argument("question_id")
    decide.add_argument("decision", choices=("approve", "reject", "needs_revision"))
    for name in ("actor", "source", "reason", "version"):
        decide.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    if args.command == "report":
        write_report()
        print(REPORT)
    elif args.command == "gate":
        try:
            print(f"准入通过：{len(admitted())} 题")
        except ValueError as exc:
            parser.exit(1, f"准入未通过：{exc}\n")
    else:
        print(json.dumps(review(args.question_id, args.decision, args.actor, args.source,
                                args.reason, args.version), ensure_ascii=False))


if __name__ == "__main__":
    main()
