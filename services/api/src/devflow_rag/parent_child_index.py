"""Build and query isolated parent/child index generations in PostgreSQL."""
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import mean, median
from time import perf_counter
from urllib.error import URLError
from urllib.request import urlopen

from fastapi import HTTPException
from sqlalchemy import select, text

from devflow_rag import knowledge, parent_child_chunking as pc
from devflow_rag.core.config import get_settings
from devflow_rag.core.database import SessionLocal, engine

BATCH_SIZE = 24
MAX_CHILDREN = 10_000


def model_fingerprint() -> tuple[str, str]:
    settings = get_settings()
    with urlopen(settings.ollama_url.rstrip("/") + "/api/tags", timeout=5) as response:
        models = json.load(response)["models"]
    for item in models:
        if item["name"] == settings.embedding_model and item["digest"]:
            return item["name"], item["digest"]
    raise ValueError("Configured embedding model is not installed")


def document_rows(base_id: int, names: tuple[str, ...] = ()) -> list[dict]:
    doc = knowledge.Document
    with SessionLocal() as db:
        select_docs = select(doc.id, doc.filename, doc.sha256, doc.stored_path, doc.product,
                             doc.product_version, doc.source_url).where(
            *knowledge.search_scope(db, base_id, ""))
        if names:
            select_docs = select_docs.where(doc.filename.in_(names))
        return [dict(row) for row in db.execute(select_docs.order_by(doc.id)).mappings()]


def corpus_fingerprint(documents: list[dict]) -> str:
    return pc.fingerprint([[row[key] for key in ("id", "filename", "sha256", "product", "product_version", "source_url")]
                           for row in documents])


def build(base_id: int, name: str, profile: pc.Profile, names: tuple[str, ...] = ()) -> dict:
    """Provision via CLI. App requests cannot create indices or trigger model batches."""
    started = perf_counter()
    config = {**pc.configuration(profile), "documents": sorted(names)}
    docs = document_rows(base_id, names)
    if not docs or (names and set(names) != {row["filename"] for row in docs}):
        raise ValueError("Requested ready documents do not exist in this knowledge base")
    model, model_hash = model_fingerprint()
    corpus = corpus_fingerprint(docs)
    config_hash = pc.fingerprint(config)
    profile_id = pc.fingerprint([base_id, name, config_hash, corpus, model, model_hash])
    identity = {"id": profile_id, "base": base_id, "name": name, "config": json.dumps(config), "config_hash": config_hash,
                "corpus": corpus, "model": model, "model_hash": model_hash}
    with engine.connect() as conn:
        lock = int(profile_id[:16], 16) - 2**63
        acquired = conn.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": lock}).scalar_one()
        conn.commit()
        if not acquired:
            raise ValueError("Profile is already being built")
        try:
            state = conn.execute(text("SELECT status, stats FROM pc_profiles WHERE id=:id"), identity).mappings().first()
            if state and state["status"] == "ready":
                return {"profile_id": profile_id, "status": "ready", "reused": True, **state["stats"]}
            conn.execute(text("""
                INSERT INTO pc_profiles(id,base_id,name,config,config_hash,corpus_hash,model,model_hash,status)
                VALUES (:id,:base,:name,CAST(:config AS jsonb),:config_hash,:corpus,:model,:model_hash,'building')
                ON CONFLICT (id) DO UPDATE SET status='building', error=NULL
            """), identity)
            conn.commit()
            try:
                with conn.begin():
                    stats = persist(conn, profile_id, docs, profile)
                    if (model_fingerprint() != (model, model_hash)
                            or corpus_fingerprint(document_rows(base_id, names)) != corpus):
                        raise ValueError("Build inputs changed during indexing")
                    stats["build_ms"] = round((perf_counter() - started) * 1000, 2)
                    conn.execute(text("""UPDATE pc_profiles SET status='ready', built_at=clock_timestamp(),
                                        stats=CAST(:stats AS jsonb) WHERE id=:id"""),
                                 {"id": profile_id, "stats": json.dumps(stats)})
            except Exception as exc:
                conn.execute(text("UPDATE pc_profiles SET status='failed',error=:error WHERE id=:id"),
                             {"id": profile_id, "error": type(exc).__name__})
                conn.commit()
                raise
            return {"profile_id": profile_id, "status": "ready", "reused": False, **stats}
        finally:
            conn.rollback()
            conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock})
            conn.commit()


def distribution(lengths: list[int]) -> dict:
    values = sorted(lengths)
    return {"mean": round(mean(values), 1), "p50": median(values),
            "p95": values[math.ceil(len(values) * .95) - 1], "max": values[-1]}


def persist(conn, profile_id: str, docs: list[dict], profile: pc.Profile) -> dict:
    parent_lengths, child_lengths = [], []
    calls = overlap = split_children = title_chars = 0
    batch = []
    model_inputs = []
    child_insert = text("""
        INSERT INTO pc_children(id,source_id,parent_id,page,parent_start,parent_end,start_offset,end_offset,
                                content,content_hash,block_kind,split,embedding)
        VALUES (:id,:source,:parent,:page,:parent_start,:parent_end,:start,:end,:content,:hash,:kind,:split,CAST(:vector AS vector))
    """)

    def flush() -> int:
        if not batch:
            return 0
        vectors = knowledge._embed(model_inputs)
        for row, vector in zip(batch, vectors, strict=True):
            if not all(math.isfinite(v) for v in vector) or not any(vector):
                raise ValueError("Invalid embedding vector")
            row["vector"] = json.dumps(vector)
        conn.execute(child_insert, batch)
        batch.clear()
        model_inputs.clear()
        return 1

    for doc in docs:
        raw = Path(doc["stored_path"]).read_bytes()
        if sha256(raw).hexdigest() != doc["sha256"]:
            raise ValueError("Original SHA-256 changed")
        source = pc.fingerprint([profile_id, doc["id"], doc["sha256"], doc["product_version"]])
        conn.execute(text("""INSERT INTO pc_sources(id,profile_id,document_id,source_hash,product,document_version)
                           VALUES (:id,:profile,:document,:hash,:product,:version)"""),
                     {"id": source, "profile": profile_id, "document": doc["id"], "hash": doc["sha256"],
                      "product": doc["product"], "version": doc["product_version"]})
        for page, original in pc.pages(doc["filename"], raw):
            for parent in pc.chunk_page(page, original, profile):
                lo, hi = parent.span.start, parent.span.end
                excerpt = original[lo:hi]
                pid = pc.fingerprint([source, page, lo, hi])
                parent_lengths.append(len(excerpt))
                conn.execute(text("""INSERT INTO pc_parents(id,source_id,page,start_offset,end_offset,section_path,content,content_hash)
                                   VALUES (:id,:source,:page,:start,:end,CAST(:path AS jsonb),:content,:hash)"""),
                             {"id": pid, "source": source, "page": page, "start": lo, "end": hi, "content": excerpt,
                              "path": json.dumps(parent.section), "hash": sha256(excerpt.encode()).hexdigest()})
                last = lo
                for child in parent.children:
                    content = original[child.start:child.end]
                    overlap += max(0, last - child.start)
                    last = child.end
                    child_lengths.append(len(content))
                    if len(child_lengths) > MAX_CHILDREN:
                        raise ValueError("Profile exceeds child budget")
                    split_children += child.split
                    batch.append({"id": pc.fingerprint([pid, child.start, child.end]), "source": source, "parent": pid,
                                  "parent_start": lo, "parent_end": hi, "page": page, "start": child.start,
                                  "end": child.end, "content": content, "hash": sha256(content.encode()).hexdigest(),
                                  "kind": child.kind, "split": child.split})
                    model_text = pc.embedding_text(content, parent.section, profile.embedding_heading)
                    model_inputs.append(model_text)
                    title_chars += len(model_text) - len(content)
                    if len(batch) == BATCH_SIZE:
                        calls += flush()
    calls += flush()
    if not child_lengths or conn.execute(text("""
        SELECT count(*) FROM pc_children c JOIN pc_sources s ON s.id=c.source_id WHERE s.profile_id=:profile
    """), {"profile": profile_id}).scalar_one() != len(child_lengths):
        raise ValueError("Incomplete child index")
    return {"documents": len(docs), "parents": len(parent_lengths), "children": len(child_lengths), "vectors": len(child_lengths),
            "parent_chars": distribution(parent_lengths), "child_chars": distribution(child_lengths),
            "overlap_chars": overlap, "overlap_ratio": round(overlap / sum(child_lengths), 4),
            "embedding_title_chars": title_chars, "split_children": split_children, "embedding_calls": calls}


def list_profiles(base_id: int) -> list[dict]:
    with SessionLocal() as db:
        if not db.execute(text("SELECT to_regclass('pc_profiles')")).scalar_one():
            return []
        return [dict(row) for row in db.execute(text("""
            SELECT id,name,config,config_hash,model,model_hash,corpus_hash,built_at,stats FROM pc_profiles
            WHERE base_id=:base AND status='ready' ORDER BY name,built_at DESC
        """), {"base": base_id}).mappings()]


def require_profile(base_id: int, profile_id: str) -> dict:
    profile = next((item for item in list_profiles(base_id) if item["id"] == profile_id), None)
    if profile is None:
        raise HTTPException(404, "Parent-child profile not found")
    if corpus_fingerprint(document_rows(base_id, tuple(profile["config"]["documents"]))) != profile["corpus_hash"]:
        raise HTTPException(409, "Parent-child profile is stale; rebuild from current documents")
    try:
        if model_fingerprint() != (profile["model"], profile["model_hash"]):
            raise HTTPException(409, "Embedding model differs from the indexed version")
    except (OSError, URLError, ValueError) as exc:
        raise HTTPException(503, "Embedding model unavailable") from exc
    return profile


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-database", required=True)
    parser.add_argument("--base-id", type=int, required=True)
    parser.add_argument("--profile", choices=PROFILES_NAMES, required=True)
    parser.add_argument("--document", action="append", default=[])
    args = parser.parse_args()
    if engine.url.database != args.confirm_database:
        parser.error("Configured database does not match --confirm-database")
    print(json.dumps(build(args.base_id, args.profile, pc.PROFILES[args.profile], tuple(args.document)),
                     ensure_ascii=False, indent=2))


PROFILES_NAMES = tuple(pc.PROFILES)


if __name__ == "__main__":
    main()
