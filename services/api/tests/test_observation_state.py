"""A-01 state matrix. The original controlled M3 dataset remains unchanged."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from devflow_rag import diagnosis, diagnosis_cases, knowledge, observations

NOW = datetime(2026, 11, 26, tzinfo=timezone.utc)
PATTERNS = [(rule.symptom, rule.pattern, rule.product == "Kubernetes") for rule in diagnosis.RULES]
C = "CrashLoopBackOff"


@pytest.mark.parametrize(("turns", "expected", "pending", "change"), [
    (["Pod A 出现 CrashLoopBackOff。"], {(None, "a", C): "ACTIVE"}, None, (None, "ACTIVE")),
    (["Pod A 出现 CrashLoopBackOff。", "Pod A 不再出现 CrashLoopBackOff。"],
     {(None, "a", C): "INACTIVE"}, None, ("ACTIVE", "INACTIVE")),
    (["Pod A 出现 CrashLoopBackOff", "Pod A 没有出现 CrashLoopBackOff", "Pod A 再次出现 CrashLoopBackOff"],
     {(None, "a", C): "ACTIVE"}, None, ("INACTIVE", "ACTIVE")),
    (["Pod A 出现 CrashLoopBackOff，Pod B 出现 CrashLoopBackOff", "Pod A 没有出现 CrashLoopBackOff"],
     {(None, "a", C): "INACTIVE", (None, "b", C): "ACTIVE"}, None, ("ACTIVE", "INACTIVE")),
    (["Pod prod/a 出现 CrashLoopBackOff，namespace dev Pod A 出现 CrashLoopBackOff",
      "Pod A (namespace:prod) 没有出现 CrashLoopBackOff"],
     {("prod", "a", C): "INACTIVE", ("dev", "a", C): "ACTIVE"}, None, ("ACTIVE", "INACTIVE")),
    (["Pod A 是否出现 CrashLoopBackOff？"], {}, "question", None),
    (["Pod A 出现 CrashLoopBackOff", "Pod A 可能出现 CrashLoopBackOff"],
     {(None, "a", C): "ACTIVE"}, "speculation", None),
    (["Pod A 出现 CrashLoopBackOff，Pod B 出现 CrashLoopBackOff", "No CrashLoopBackOff"],
     {(None, "a", C): "ACTIVE", (None, "b", C): "ACTIVE"}, "ambiguous_subject", None),
    (["Pod A 出现 CrashLoopBackOff", "CPU 利用率 30%"], {(None, "a", C): "ACTIVE"}, None, None),
    (["Pod A 出现 CrashLoopBackOff\nPod A 出现 CrashLoopBackOff", "Pod A is in CrashLoopBackOff"],
     {(None, "a", C): "ACTIVE"}, None, None),
    (["Pod A has no CrashLoopBackOff\nPod A is in CrashLoopBackOff"],
     {(None, "a", C): "CONFLICTED"}, None, (None, "CONFLICTED")),
    (["Pod A is in CrashLoopBackOff", "Pod A is no longer in CrashLoopBackOff"],
     {(None, "a", C): "INACTIVE"}, None, ("ACTIVE", "INACTIVE")),
    (["Pod A is in CrashLoopBackOff", "Pod A has no CrashLoopBackOff", "Pod A is in CrashLoopBackOff again"],
     {(None, "a", C): "ACTIVE"}, None, ("INACTIVE", "ACTIVE")),
    (["Is Pod A in CrashLoopBackOff?"], {}, "question", None),
    (["Pod A is in CrashLoopBackOff", "Pod A may be in CrashLoopBackOff"],
     {(None, "a", C): "ACTIVE"}, "speculation", None),
    (["Pod A was in CrashLoopBackOff"], {}, "historical", None),
    (["文档示例 CrashLoopBackOff"], {}, "unresolved", None),
    (["Pod blue/a is in CrashLoopBackOff", "No CrashLoopBackOff"],
     {("blue", "a", C): "INACTIVE"}, None, ("ACTIVE", "INACTIVE")),
    (["Pod prod/a is in CrashLoopBackOff; Pod dev/a is in CrashLoopBackOff", "Pod A has no CrashLoopBackOff"],
     {("prod", "a", C): "ACTIVE", ("dev", "a", C): "ACTIVE"}, "ambiguous_subject", None),
], ids=["T01", "T02", "T03", "T04", "T05", "T06-zh", "T07-zh", "T08", "T09", "T10", "T11",
        "T20-en", "T03-en", "T06-en", "T07-en", "historical", "unresolved", "inherit", "namespace-ambiguity"])
def test_state_matrix(turns, expected, pending, change):
    history = []
    for turn_id, text in enumerate(turns, 1):
        new = observations.extract(text, PATTERNS, history, turn_id, NOW, "case")
        for item in new:
            span = item["source_span"]
            assert text[span["start"]:span["end"]] == item["source_text"]
            assert text.count("\n", 0, span["start"]) + 1 == span["line"]
        history.extend(new)
    states, changes, pending_items = observations.reduce(history, len(turns))
    actual = {(item["subject"]["namespace"], item["subject"]["name"], item["predicate"]): item["status"]
              for item in states}
    assert actual == expected and len(actual) == len(states)
    assert {item["reason"] for item in pending_items} == ({pending} if pending else set())
    if change:
        assert change in {(item["from_status"], item["status"]) for item in changes}
    else:
        assert not changes
    if "CONFLICTED" in expected.values():
        assert len(states[0]["observation_ids"]) == 2
    if len(turns) > 1 and pending:
        assert all(state["turn_id"] == 1 for state in states)


def test_T12_T13_T14_candidate_support_is_scoped_and_reactivates(monkeypatch):
    queries = []

    def search(_, query, **kwargs):
        queries.append(query)
        return [{"excerpt": "CrashLoopBackOff indicates repeated restarts", "score": 1}]

    monkeypatch.setattr(knowledge, "search", search)
    history = []
    for turn, (text, supported) in enumerate([
        ("Pod A is in CrashLoopBackOff; Pod B is in CrashLoopBackOff", {"a", "b"}),
        ("Pod A has no CrashLoopBackOff", {"b"}),
        ("Pod B has no CrashLoopBackOff", set()),
        ("Pod A is in CrashLoopBackOff again", {"a"}),
    ], 1):
        queries.clear()
        report = diagnosis.report_for_observations(1, text, history, turn, NOW, "test")
        actual = {support["subject"]["name"] for item in report["hypotheses"] for support in item["supports"]}
        assert actual == supported
        assert len(queries) == int(bool(supported))
        history.extend(report["observations"])


def test_T16_legacy_snapshot_keeps_original_payload_and_unknown_span():
    report = {"observed_signals": [{"symptom": C, "line": 2, "observed_in": 1}]}
    legacy = SimpleNamespace(case_id="case", revision=2, created_at=NOW, report=report)
    history = diagnosis_cases.observation_history([legacy])
    assert history[0]["source_text"] is None
    assert history[0]["source_span"] == {"start": None, "end": None, "line": 2}
    assert history[0]["subject"] == observations.scope()
    current = observations.extract("No CrashLoopBackOff", PATTERNS, history, 3, NOW, "case")
    states, changes, _ = observations.reduce(history + current, 3)
    assert states[0]["status"] == "INACTIVE" and changes[0]["from_status"] == "ACTIVE"
    assert legacy.report == {"observed_signals": [{"symptom": C, "line": 2, "observed_in": 1}]}


def test_T18_no_evidence_keeps_unconfirmed_hypothesis_out(monkeypatch):
    monkeypatch.setattr(knowledge, "search", lambda *_args, **_kwargs: [
        {"excerpt": "Reverse proxy documentation", "score": 1},
    ])
    report = diagnosis.report_for_observations(1, "HTTP/1.1 502", [], 1, NOW)
    assert report["observation_states"][0]["status"] == "ACTIVE"
    assert report["status"] == "insufficient_evidence" and not report["hypotheses"]
    assert report["follow_up"][0]["symptom"] == "HTTP 502"
