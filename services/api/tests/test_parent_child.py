from hashlib import sha256
import os

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import IntegrityError

from devflow_rag import knowledge, parent_child_chunking as pc, parent_child_index as index, parent_child_retrieval as retrieval
from devflow_rag.core.database import engine
from evaluate_v11_parent_child import covered, metrics, overlaps, supports


MARKDOWN = """# Top
Some opening text.

## Configuration
Use the example below.

```yaml
# YAML comment, not a heading
answer: true
```

| Key | Value |
| --- | --- |
| mode | test |

1. First item.
2. Second item.

### Details
Now restart the local example.
"""


def test_p01_p02_flat_unchanged_and_markdown_heading_fence():
    raw = MARKDOWN.encode()
    assert knowledge._chunks("test.md", raw)[0] == ("Top", None, "Some opening text.")
    sections = pc.sections(MARKDOWN, markdown=True)
    assert [path for path, _ in sections] == [("Top",), ("Top", "Configuration"), ("Top", "Configuration", "Details")]
    assert "YAML comment" in next(MARKDOWN[b.start:b.end] for b in sections[1][1] if b.kind == "code")
    assert [b.kind for b in sections[1][1]] == ["heading", "paragraph", "code", "table", "list"]


def test_p03_p05_p06_p10_p11_p12_parent_child_bounds_structure_and_stability():
    source = MARKDOWN + "\n## Long\n\n" + ("a very long line and several words " * 80)
    profile = pc.Profile(350, 160, 200, 20, minimum=45)
    parents = pc.chunk_page(0, source, profile)
    assert parents == pc.chunk_page(0, source, profile)
    assert any(b.split for p in parents for b in p.children)
    assert any("| Key | Value |" in source[b.start:b.end] and "| mode | test |" in source[b.start:b.end]
               for p in parents for b in p.children)
    assert any("1. First item.\n2. Second item." in source[b.start:b.end] for p in parents for b in p.children)
    assert all(0 <= p.span.start < p.span.end <= len(source) and p.span.end - p.span.start <= 350 for p in parents)
    for p in parents:
        for b in p.children:
            anchor = source[p.span.start:p.span.end]
            assert b.start >= p.span.start and b.end <= p.span.end and 0 < b.end - b.start <= 200
            assert anchor[b.start-p.span.start:b.end-p.span.start] == source[b.start:b.end]


def test_p05_page_boundaries_and_title_is_separate():
    raw = b"# One\r\n\r\nSource\rBody"
    assert pc.pages("test.md", raw) == [(0, "# One\n\nSource\nBody")]
    original = "# One\nbody"
    parent, = pc.chunk_page(1, original, pc.PROFILES["pc-small"])
    assert parent.page == 1 and not parent.section
    assert pc.embedding_text("body", ("One",), True) == "One\n\nbody"


def test_p07_fingerprints_include_chunking_parameters():
    config = pc.configuration(pc.PROFILES["pc-small"])
    assert pc.fingerprint(config) != pc.fingerprint(pc.configuration(pc.PROFILES["pc-medium"]))
    assert pc.fingerprint(config) == pc.fingerprint(dict(reversed(list(config.items()))))


def test_p21_parent_original_and_child_hash_mismatch_stops(monkeypatch):
    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, *args):
            class Rows:
                def mappings(self):
                    return [{"parent_id": "p", "document_id": "d", "sha256": "sha", "page": None,
                             "source_start": 0, "source_end": 4, "excerpt": "abcd",
                             "content_hash": sha256(b"abcd").hexdigest()}]
            return Rows()

    monkeypatch.setattr(retrieval, "SessionLocal", Session)
    monkeypatch.setattr(knowledge, "source_text", lambda *a, **kw: {"text": "abcd", "sha256": "sha"})
    hit = {"parent_id": "p", "source_start": 1, "source_end": 3, "excerpt": "bc",
           "content_hash": sha256(b"bc").hexdigest()}
    assert list(retrieval.select_parents(1, "profile", [hit, hit])) == ["p"]
    with pytest.raises(HTTPException) as exc:
        retrieval.select_parents(1, "profile", [{**hit, "excerpt": "bx"}])
    assert exc.value.status_code == 409


def test_p23_span_contract_version_containment_and_parent_only():
    source = {"document_id": "d", "sha256": "s", "document_version": "1", "page": 2, "start": 3, "end": 8}
    hit = {"document_id": "d", "sha256": "s", "product_version": "1", "page": 2,
           "source_start": 2, "source_end": 5, "rank": 1, "parent_id": "p"}
    parent = {**hit, "source_end": 9}
    assert overlaps(hit, source) and not supports(hit, source)
    assert supports(parent, source)
    assert not supports({**parent, "product_version": "2"}, source)
    assert not supports({**parent, "page": 1}, source)
    result = metrics({"candidates": [hit], "pool": [hit]}, {"p": parent}, [source])
    assert result["rank"] is None and result["overlap_rank"] == 1
    assert result["parent_only_spans_at_5"] == covered([parent], [source]) == 1


@pytest.fixture
def hierarchy_db(monkeypatch):
    url = os.getenv("V1103_TEST_DATABASE_URL")
    if not url and not os.getenv("V1103_REAL_INDEX"):
        pytest.skip("requires built isolated hierarchy")
    target = create_engine(url or engine.url)
    assert target.url.database == "v1103_development" and target.url.port == 55432
    assert target.url.host in {"localhost", "127.0.0.1"}
    sessions = sessionmaker(bind=target)
    try:
        monkeypatch.setattr(index, "engine", target)
        for module in (knowledge, index, retrieval):
            monkeypatch.setattr(module, "SessionLocal", sessions)
        yield target
    finally:
        target.dispose()


def test_p04_p08_p09_p13_p15_to_p22_live_db_and_models(hierarchy_db):
    profiles = index.list_profiles(1)
    pilot = next(p for p in profiles if p["config"]["documents"])
    assert len(index.list_profiles(2)) == 0
    with pytest.raises(HTTPException) as exc:
        index.require_profile(2, pilot["id"])
    assert exc.value.status_code == 404
    result = retrieval.compare(1, pilot["id"], "Kubernetes hostnames Service 怎么查 EndpointSlice？", 5,
                               product="Kubernetes", cross_encoder=True, include_candidates=True)
    assert result["stages"]["dense"]["hits"] and result["stages"]["bm25"]["hits"] and result["stages"]["rrf"]["hits"]
    assert {h["document_id"] for h in result["stages"]["dense"]["hits"]} == {
        h["document_id"] for h in result["parents"].values()}
    for mode in ("dense_cross_encoder", "hybrid_cross_encoder"):
        stage = result["stages"][mode]
        assert stage["model"]["executed"] and stage["hits"][0]["token_trace"]["max_length"] == 256
        assert len({h["parent_id"] for h in stage["hits"]}) == len(stage["parent_trace"])
    with hierarchy_db.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM chunks")).scalar_one() == 839
        with pytest.raises(IntegrityError):
            conn.execute(text("UPDATE pc_children SET page=page+1 WHERE id=(SELECT id FROM pc_children LIMIT 1)"))
        conn.rollback()
        with pytest.raises(IntegrityError):
            conn.execute(text("""UPDATE pc_children SET end_offset=parent_end+1
                               WHERE id=(SELECT id FROM pc_children LIMIT 1)"""))
        conn.rollback()
    rebuilt = index.build(1, pilot["name"], pc.PROFILES[pilot["name"]], tuple(pilot["config"]["documents"]))
    assert rebuilt["profile_id"] == pilot["id"] and rebuilt["reused"]


def test_p14_failed_vector_batch_never_publishes(monkeypatch, hierarchy_db):
    def fail(*args):
        raise TimeoutError("induced before real embedding")
    monkeypatch.setattr(knowledge, "_embed", fail)
    with pytest.raises(TimeoutError):
        index.build(1, "failure-injection", pc.PROFILES["pc-small"], ("docker-bridge.md",))
    with hierarchy_db.connect() as conn:
        assert conn.execute(text("SELECT status FROM pc_profiles WHERE name='failure-injection'")).scalar_one() == "failed"
        assert conn.execute(text("""SELECT count(*) FROM pc_sources s JOIN pc_profiles p ON p.id=s.profile_id
                                    WHERE p.name='failure-injection'""")).scalar_one() == 0
