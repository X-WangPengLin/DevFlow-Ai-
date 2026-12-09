"""Isolated independent-pilot evaluation. Never run before human review and freeze."""

import argparse
import hashlib
import json
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services/api/src"))

from devflow_rag import knowledge, pilot_review
from devflow_rag.core.config import get_settings

ARCHIVE_RECORD = ROOT / "datasets/m1-independent-offline-archive.json"
FREEZE = ROOT / "data/m1-independent-pilot-freeze.json"
RUNS = ROOT / "data/evaluation-runs"
BASE_NAME = "M1 Independent Pilot — isolated"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def expected_sources() -> dict[str, dict]:
    sources = json.loads((ROOT / "datasets/m1-independent-source-candidates.json").read_text())["sources"]
    deps = json.loads((ROOT / "datasets/m1-independent-source-dependencies.json").read_text())["dependencies"]
    result = {}
    for item in sources + deps:
        if not item.get("local_original"):
            continue
        parent = next((source for source in sources if source["id"] == item.get("parent_source_id")), item)
        # YAML and properties are uploaded as plain-text Markdown aliases. Their bytes and
        # source SHA-256 remain unchanged, and offsets still address the original text.
        filename = Path(item["local_original"]).name
        if not filename.endswith(".md"):
            filename += ".md"
        result[item["id"]] = {"filename": filename, "sha256": item["sha256"],
                              "source_url": item["raw_url"], "product": parent["product"],
                              "product_version": parent.get("product_version"),
                              "path": item["local_original"]}
    if len(result) != 16 or len({x["filename"] for x in result.values()}) != 16:
        raise ValueError("Expected 16 unique independent source documents")
    return result


def code_fingerprint() -> dict:
    paths = ["services/api/pilot_evaluation.py", "services/api/src/devflow_rag/knowledge.py",
             "services/api/src/devflow_rag/core/config.py", "services/api/src/devflow_rag/core/database.py",
             "services/api/src/devflow_rag/pilot_review.py", "services/api/uv.lock"]
    files = {path: digest((ROOT / path).read_bytes()) for path in paths}
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    return {"git_commit": commit, "file_sha256": files}


def review_gate() -> tuple[list[dict], str, str]:
    questions, dataset_sha = pilot_review.load_questions()
    events = pilot_review.history()
    if len(questions) != 20:
        raise ValueError("Pilot dataset must contain 20 questions")
    for question in questions:
        roles = pilot_review.latest_roles(events, question["id"], pilot_review.question_version(question), dataset_sha)
        owner, second = roles.get("owner"), roles.get("second")
        if not owner or not second or owner["actor"].casefold() == second["actor"].casefold():
            raise ValueError(f"Two distinct human reviews are required: {question['id']}")
        if owner["decision"] == second["decision"]:
            decision = owner["decision"]
        else:
            adjudicator = roles.get("adjudicator")
            if not adjudicator or adjudicator["actor"].casefold() in {
                    owner["actor"].casefold(), second["actor"].casefold()}:
                raise ValueError(f"Independent adjudication is required: {question['id']}")
            decision = adjudicator["decision"]
        if decision != "approved":
            raise ValueError(f"Question is not approved: {question['id']}")
        if not owner["source_verified"] or not second["source_verified"]:
            raise ValueError(f"Source verification is missing: {question['id']}")
    return questions, dataset_sha, events[-1]["event_hash"] if events else ""


def freeze_gate(freeze_path: Path = FREEZE) -> tuple[list[dict], dict, dict]:
    # Review and archive gates precede any database, embedding, search, or model access.
    questions, dataset_sha, audit_head = review_gate()
    if not ARCHIVE_RECORD.is_file():
        raise ValueError("Offline archive record is missing")
    archive = json.loads(ARCHIVE_RECORD.read_text())
    archive_file = ROOT / archive["archive_path"]
    if not archive["extracted_hashes_verified"] or digest(archive_file.read_bytes()) != archive["archive_sha256"]:
        raise ValueError("Offline archive is missing or changed")
    if not freeze_path.is_file():
        raise ValueError("Signed freeze manifest is missing")
    frozen = json.loads(freeze_path.read_text())
    if (frozen.get("status") != "frozen" or not frozen.get("signed_by") or not frozen.get("signed_at")
            or frozen.get("dataset_sha256") != dataset_sha
            or frozen.get("archive_sha256") != archive["archive_sha256"]
            or frozen.get("review_history_head") != audit_head
            or frozen.get("code_fingerprint") != code_fingerprint()):
        raise ValueError("Freeze manifest is incomplete or does not match current inputs")
    settings = get_settings()
    if (frozen.get("embedding_model") != settings.embedding_model
            or frozen.get("generation_model") != settings.chat_model
            or frozen.get("retrieval_config") != {"algorithm": "dense", "top_k": 5,
                                                  "min_similarity": settings.min_similarity}):
        raise ValueError("Model or retrieval configuration differs from freeze manifest")
    return questions, frozen, expected_sources()


def freeze_template(base_id: int) -> dict:
    # Outputs a draft for a human decision; it never marks the set frozen.
    _, dataset_sha, audit_head = review_gate()
    archive = json.loads(ARCHIVE_RECORD.read_text())
    if digest((ROOT / archive["archive_path"]).read_bytes()) != archive["archive_sha256"]:
        raise ValueError("Offline archive changed")
    isolated_base(base_id, expected_sources(), require_full=True)
    settings = get_settings()
    return {"status": "draft", "signed_by": "", "signed_at": "", "base_id": base_id,
            "dataset_sha256": dataset_sha, "archive_sha256": archive["archive_sha256"],
            "review_history_head": audit_head, "code_fingerprint": code_fingerprint(),
            "embedding_model": settings.embedding_model, "generation_model": settings.chat_model,
            "retrieval_config": {"algorithm": "dense", "top_k": 5,
                                 "min_similarity": settings.min_similarity}}


def isolated_base(base_id: int, expected: dict[str, dict], require_full: bool) -> None:
    with knowledge.SessionLocal() as session:
        base = session.get(knowledge.KnowledgeBase, base_id)
        if base is None or base.name != BASE_NAME:
            raise ValueError("Expected dedicated independent pilot knowledge base")
        docs = session.scalars(select(knowledge.Document).where(
            knowledge.Document.knowledge_base_id == base_id)).all()
    actual = {(doc.filename, doc.sha256, doc.source_url) for doc in docs if doc.status == "ready"}
    wanted = {(item["filename"], item["sha256"], item["source_url"]) for item in expected.values()}
    if len(docs) != len(actual) or (actual != wanted if require_full else bool(docs)):
        raise ValueError("Independent base contains missing, duplicate, failed, or extra documents")


def prepare_empty_base() -> dict:
    # This creates only an empty namespace; no source is uploaded or embedded.
    with knowledge.SessionLocal.begin() as session:
        base = session.scalar(select(knowledge.KnowledgeBase).where(knowledge.KnowledgeBase.name == BASE_NAME))
        if base is None:
            base = knowledge.KnowledgeBase(name=BASE_NAME)
            session.add(base)
            session.flush()
        base_id = base.id
    isolated_base(base_id, expected_sources(), require_full=False)
    return {"base_id": base_id, "name": BASE_NAME, "document_count": 0}


def import_approved_sources(base_id: int) -> dict:
    # Import is a later, explicit command. Review approval is mandatory, and the
    # base must be empty so development documents cannot be mixed in.
    review_gate()
    expected = expected_sources()
    isolated_base(base_id, expected, require_full=False)
    sources = json.loads((ROOT / "datasets/m1-independent-source-candidates.json").read_text())["sources"]
    deps = json.loads((ROOT / "datasets/m1-independent-source-dependencies.json").read_text())["dependencies"]
    by_id = {item["id"]: item for item in sources + deps if item.get("local_original")}
    for source_id, target in expected.items():
        item = by_id[source_id]
        data = (ROOT / item["local_original"]).read_bytes()
        if digest(data) != item["sha256"]:
            raise ValueError(f"Pinned source changed: {source_id}")
        result = knowledge.ingest(base_id, target["filename"], data, target["source_url"],
                                  target["product"], target["product_version"])
        if result["status"] != "ready":
            raise ValueError(f"Import failed: {source_id}")
    isolated_base(base_id, expected, require_full=True)
    return {"base_id": base_id, "document_count": len(expected), "source_ids": list(expected)}


def evidence_ranks(question: dict, hits: list[dict], expected: dict[str, dict]) -> list[int | None]:
    ranks: list[int | None] = []
    for evidence in question["evidence"]:
        filename = expected[evidence["source_id"]]["filename"]
        intervals: list[tuple[int, int]] = []
        first_complete = None
        for n, hit in enumerate(hits, 1):
            if (hit["filename"] != filename or hit["sha256"] != evidence["sha256"]
                    or hit["source_start"] is None or hit["source_end"] is None):
                continue
            intervals.append((hit["source_start"], hit["source_end"]))
            cursor = evidence["start"]
            for start, end in sorted(intervals):
                if end <= cursor:
                    continue
                if start > cursor:
                    break
                cursor = max(cursor, end)
                if cursor >= evidence["end"]:
                    first_complete = n
                    break
            if first_complete is not None:
                break
        ranks.append(first_complete)
    return ranks


def evaluate(base_id: int) -> Path:
    questions, frozen, expected = freeze_gate()
    if frozen.get("base_id") != base_id:
        raise ValueError("Base ID does not match freeze manifest")
    isolated_base(base_id, expected, require_full=True)
    settings = get_settings()
    metadata = {"dataset_sha256": frozen["dataset_sha256"], "archive_sha256": frozen["archive_sha256"],
                "review_history_head": frozen["review_history_head"], "code_fingerprint": code_fingerprint(),
                "embedding_model": settings.embedding_model, "generation_model": settings.chat_model,
                "retrieval_config": frozen["retrieval_config"], "base_id": base_id,
                "started_at": datetime.now(timezone.utc).isoformat()}
    rows = [{"type": "run_metadata", **metadata}]
    for question in questions:
        if question["answerable"]:
            hits = knowledge.search(base_id, question["question"], limit=50)
            ranks = evidence_ranks(question, hits, expected)
            result = {"evidence_ranks": ranks, "all_evidence_top5": all(r is not None and r <= 5 for r in ranks),
                      "all_evidence_top50": all(r is not None for r in ranks),
                      "retrieval_hits": hits, "answer_result": None, "human_faithfulness": None}
        else:
            answer = knowledge.answer(base_id, question["question"])
            result = {"correct_refusal": not answer["answerable"] and not answer["citations"],
                      "answer_result": answer, "human_faithfulness": None}
        rows.append({"type": "question_result", "question_id": question["id"],
                     "question_version": pilot_review.question_version(question), **result})
    RUNS.mkdir(parents=True, exist_ok=True)
    output = RUNS / f"m1-independent-pilot-{uuid.uuid4().hex}.jsonl"
    with output.open("x", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["check", "prepare-empty-base", "import-approved-sources",
                                            "freeze-template", "run"])
    parser.add_argument("--base-id", type=int)
    args = parser.parse_args()
    try:
        if args.command == "check":
            freeze_gate()
            print("Freeze gate passed")
        elif args.command == "prepare-empty-base":
            print(json.dumps(prepare_empty_base(), ensure_ascii=False))
        elif args.command == "import-approved-sources":
            if args.base_id is None:
                raise ValueError("--base-id is required")
            print(json.dumps(import_approved_sources(args.base_id), ensure_ascii=False))
        elif args.command == "freeze-template":
            if args.base_id is None:
                raise ValueError("--base-id is required")
            print(json.dumps(freeze_template(args.base_id), ensure_ascii=False, indent=2))
        else:
            if args.base_id is None:
                raise ValueError("--base-id is required")
            print(evaluate(args.base_id))
    except ValueError as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
