"""Initialization and dependency checks shared by the CLI and health endpoint."""
import argparse
from getpass import getpass
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import text

from devflow_rag import access, agent_harness, knowledge
from devflow_rag.core.config import get_settings
from devflow_rag.core.database import SessionLocal

HEAD = "0011_conversation_summary"
ROOT = Path(__file__).resolve().parents[4]


def db_state() -> dict:
    with SessionLocal() as session:
        row = session.execute(text("""
            SELECT current_database() AS database, to_regclass('public.alembic_version') IS NOT NULL AS migrated,
                (SELECT extversion FROM pg_extension WHERE extname='vector') AS vector,
                to_regclass('agent_checkpoint.checkpoints') IS NOT NULL AS checkpointer,
                to_regclass('agent_checkpoint.checkpoint_blobs') IS NOT NULL AS checkpoint_blobs,
                to_regclass('agent_checkpoint.checkpoint_writes') IS NOT NULL AS checkpoint_writes,
                to_regclass('public.devflow_accounts') IS NOT NULL AS accounts
        """)).mappings().one()
        state = dict(row)
        state["revision"] = (session.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
                             if row["migrated"] else None)
        return state


def readiness() -> JSONResponse:
    settings = get_settings()
    try:
        db = db_state()
        database = bool(db["vector"] and db["checkpointer"] and db["checkpoint_blobs"] and db["checkpoint_writes"]
                        and db["revision"] == HEAD and (settings.auth_mode != "session" or db["accounts"]))
    except Exception:
        database = False
    try:
        model = knowledge.model_status()
        models = model["embedding_ready"] and model["chat_ready"]
    except (HTTPException, KeyError, TypeError):
        models = False
    weights = Path(settings.rerank_dir or ROOT / "data/models/mmarco-minilm-arm64")
    python = Path(settings.rerank_python or ROOT / "data/models/rerank-venv/bin/python")
    reranker = ("disabled" if not settings.rerank_enabled else "files_present_inference_unverified"
                if python.is_file() and all((weights / name).is_file() for name in
                                           ("model_qint8_arm64.onnx", "tokenizer.json"))
                else "unavailable")
    ready = database and models and (settings.rerank_allow_fallback or reranker != "unavailable")
    return JSONResponse({"status": "ready" if ready else "unready", "database": database,
                         "ollama_models_present": models, "reranker": reranker}, status_code=200 if ready else 503,
                        headers={"Cache-Control": "no-store"})


def create_account(username: str, password: str, role: str | None):
    if not access.USERNAME.fullmatch(username) or not 12 <= len(password) <= 256:
        raise ValueError("Choose a lowercase account name and a password of 12–256 characters")
    with SessionLocal.begin() as session:
        created = session.execute(text("""
            INSERT INTO devflow_accounts(id,username,password_hash,review_role)
            VALUES(:id,:username,:password,:role) ON CONFLICT(username) DO NOTHING RETURNING id
        """), {"id": uuid4(), "username": username, "password": access.password_hash(password), "role": role}).scalar()
        if created is None:
            raise ValueError("Account already exists")
        return created


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("checkpointer")
    sub.add_parser("doctor")
    user = sub.add_parser("create-user")
    user.add_argument("username")
    user.add_argument("--review-role", choices=["owner", "second", "adjudicator"])
    args = parser.parse_args()
    if args.command == "checkpointer":
        if db_state()["revision"] != HEAD:
            parser.error("Run Alembic upgrade head on the authorized target first")
        agent_harness.setup()
        print("Checkpointer initialized")
    elif args.command == "doctor":
        import json
        print(json.dumps(db_state(), sort_keys=True))
        status = readiness()
        print(status.body.decode())
        raise SystemExit(0 if status.status_code == 200 else 2)
    else:
        password = getpass("Password: ")
        if password != getpass("Repeat password: "):
            parser.error("Passwords do not match")
        try:
            create_account(args.username, password, args.review_role)
        except ValueError as exc:
            parser.error(str(exc))
        print("Account created")


if __name__ == "__main__":
    main()
