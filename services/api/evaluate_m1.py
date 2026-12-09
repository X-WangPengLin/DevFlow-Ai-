"""Run a small candidate retrieval check against the live M1 API.

These questions are agent prepared candidates, not human reviewed gold labels.
"""
import json
import csv
import hashlib
import sys
from datetime import datetime, timezone
import subprocess
from collections import Counter
from pathlib import Path
from urllib.request import Request, urlopen

from pypdf import PdfReader

from m1_candidate_audit import admitted, export_reviewed
from devflow_rag.core.config import get_settings


API = "http://127.0.0.1:8000"
DATASET = Path(__file__).resolve().parents[2] / "datasets/m1-candidate-questions.jsonl"
REVIEWED = Path(__file__).resolve().parents[2] / "datasets/m1-review-queue.csv"
ROOT = Path(__file__).resolve().parents[2]


def validate_reviewed(rows: list[dict[str, str]]) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    approved = [row for row in rows if row["review_status"] == "approved"]
    if len(approved) < 50:
        raise ValueError(f"Formal baseline requires 50 approved questions; found {len(approved)}")
    if any(not row["reviewer"].strip() or not row["reviewed_at"].strip() for row in approved):
        raise ValueError("Each approved question needs reviewer and reviewed_at")
    if len({row["id"] for row in approved}) != len(approved):
        raise ValueError("Duplicate review IDs")
    positives = [row for row in approved if row["answerable"] == "true"]
    negatives = [row for row in approved if row["answerable"] == "false"]
    if len(positives) + len(negatives) != len(approved) or not positives or not negatives:
        raise ValueError("Approved questions need valid answerable labels of both types")
    for row in positives:
        filename = row["filename"]
        if Path(filename).name != filename:
            raise ValueError(f"Invalid filename in {row['id']}")
        paths = [ROOT / "data/samples" / filename, ROOT / "data/samples/pinned" / filename]
        path = next((candidate for candidate in paths if candidate.is_file()), None)
        if path is None:
            raise ValueError(f"Source file missing for {row['id']}: {filename}")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != row["source_sha256"]:
            raise ValueError(f"Source hash changed for {row['id']}")
        if path.suffix.lower() == ".pdf":
            pages = PdfReader(path).pages
            page = int(row["page"])
            if page < 1 or page > len(pages):
                raise ValueError(f"Invalid page for {row['id']}")
            source_text = pages[page - 1].extract_text() or ""
        else:
            if row["page"]:
                raise ValueError(f"Markdown source must not have a page for {row['id']}")
            source_text = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        start, end = int(row["source_start"]), int(row["source_end"])
        if start < 0 or end <= start or end > len(source_text) or source_text[start:end].lower() != row["evidence"].lower():
            raise ValueError(f"Evidence span no longer matches source for {row['id']}")
    return positives, negatives


def post(path: str, payload: dict) -> object:
    request = Request(API + path, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=180) as response:
        return json.load(response)


def check_corpus(base_id: int, embedding_model: str, manifest: list[dict], *,
                 indexed_only: bool = False) -> list[dict]:
    with urlopen(f"{API}/api/knowledge-bases/{base_id}/documents", timeout=30) as response:
        documents = json.load(response)
    expected = Counter((row["filename"], row["sha256"]) for row in manifest)
    if indexed_only:
        # Retrieval ignores non-ready rows. Missing fixed documents still fail the set check.
        documents = [row for row in documents if row["status"] == "ready"]
    actual = Counter((row["filename"], row["sha256"]) for row in documents)
    usable = all(row["status"] == "ready" and row["embedding_model"] == embedding_model
                 and row["chunk_count"] > 0 for row in documents)
    if actual != expected or not usable:
        raise ValueError(f"知识库 {base_id} 与固定语料不一致，或存在未就绪、模型不符的文档")
    return sorted(documents, key=lambda row: row["filename"])


def main(base_id: int, reviewed: bool = False) -> None:
    if reviewed:
        try:
            rows = admitted()
        except (ValueError, KeyError) as exc:
            raise SystemExit(str(exc)) from exc
        snapshot = export_reviewed().read_bytes()
        settings = get_settings()
        manifest_bytes = (ROOT / "datasets/m1-corpus-manifest.json").read_bytes()
        manifest = json.loads(manifest_bytes)
        indexed_documents = check_corpus(base_id, settings.embedding_model, manifest)
        positives = [row for row in rows if row["answerable"] == "true"]
        negatives = [row for row in rows if row["answerable"] == "false"]
        matched = 0
        results = []
        for row in positives:
            hits = post(f"/api/knowledge-bases/{base_id}/search", {"question": row["question"]})
            found = any(hit["filename"] == row["filename"] and hit["sha256"] == row["source_sha256"]
                        and (not row["page"] or hit["page"] == int(row["page"]))
                        and hit["source_start"] is not None
                        and hit["source_start"] < int(row["source_end"])
                        and hit["source_end"] > int(row["source_start"]) for hit in hits)
            matched += found
            results.append({"id": row["id"], "question": row["question"], "answerable": True,
                            "evidence_found_top5": found, "source": row["filename"]})
            print(json.dumps({"id": row["id"], "hit_at_5": found}, ensure_ascii=False))
        refused = 0
        for row in negatives:
            response = post(f"/api/knowledge-bases/{base_id}/answer", {"question": row["question"]})
            correct = not response["answerable"] and not response["citations"]
            refused += correct
            results.append({"id": row["id"], "question": row["question"], "answerable": False,
                            "correct_refusal": correct})
        if check_corpus(base_id, settings.embedding_model, manifest) != indexed_documents:
            raise ValueError("知识库在评测期间发生变化，请重新执行")
        if export_reviewed().read_bytes() != snapshot:
            raise ValueError("审核题集在评测期间发生变化，请重新执行")
        run = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        destination = ROOT / "data/evaluation-runs" / f"m1-development-{run}"
        destination.mkdir(parents=True, exist_ok=False)
        (destination / "results.jsonl").write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in results))
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        dataset_hash = hashlib.sha256(snapshot).hexdigest()
        corpus_hash = hashlib.sha256(manifest_bytes).hexdigest()
        summary = ["# M1 开发诊断集 Dense 基线", "", f"运行时间（UTC）：{run}；知识库 ID：{base_id}。",
                   "", "此 50 题曾用于开发调试，不属于独立锁定测试集。", "",
                   f"题集 SHA-256：`{dataset_hash}`；语料清单 SHA-256：`{corpus_hash}`；Git HEAD：`{revision}`。",
                   f"Embedding：`{settings.embedding_model}`；生成模型：`{settings.chat_model}`；检索：现有 Dense Top-5。", "",
                   f"指定证据 Top-5 命中：{matched}/{len(positives)}；负例正确拒答：{refused}/{len(negatives)}。",
                   "", "| 题号 | 结果 |", "|---|---|"]
        summary.extend(f"| {item['id']} | {'命中' if item.get('evidence_found_top5') else '未命中' if item['answerable'] else '正确拒答' if item['correct_refusal'] else '未正确拒答'} |" for item in results)
        (destination / "report.md").write_text("\n".join(summary) + "\n")
        print(json.dumps({"report": str(destination / "report.md"), "results": str(destination / "results.jsonl"),
                          "reviewed": len(positives) + len(negatives), "evidence_recall_at_5": matched / len(positives),
                          "correct_refusal_rate": refused / len(negatives), "positive_questions": len(positives),
                          "negative_questions": len(negatives)}, ensure_ascii=False))
        return
    rows = [json.loads(line) for line in DATASET.read_text().splitlines() if line.strip()]
    matches = 0
    positive = 0
    for row in rows:
        if not row["answerable"]:
            continue
        positive += 1
        hits = post(f"/api/knowledge-bases/{base_id}/search", {"question": row["question"]})
        found = any(hit["filename"] == row["filename"] and row["evidence"].lower() in hit["excerpt"].lower() for hit in hits)
        matches += found
        print(json.dumps({"question": row["question"], "hit_at_5": found, "top_filename": hits[0]["filename"] if hits else None}, ensure_ascii=False))
    print(json.dumps({"candidate_evidence_recall_at_5": matches / positive if positive else None,
                      "matched": matches, "positive_questions": positive, "total_candidates": len(rows),
                      "human_reviewed": 0}, ensure_ascii=False))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 1, "--reviewed" in sys.argv)
