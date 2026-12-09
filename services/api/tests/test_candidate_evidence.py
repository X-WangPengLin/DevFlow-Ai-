from datetime import datetime, timezone

import pytest

from devflow_rag import diagnosis, knowledge

NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)
BACKGROUND = {"excerpt": "FailedScheduling may be caused by insufficient resources.", "score": 1}


@pytest.mark.parametrize(("detail", "expected", "visible"), [
    ("", "background", True),
    (": Insufficient cpu", "case_supported", True),
    (": nodes did not match Pod's node selector", "competing", True),
    (": nodes did not match Pod node selector", "competing", True),
    (": nodes didn't match Pod's node affinity/selector", "competing", True),
    (": enough resources", "contradicted", False),
    (": Insufficient cpu and enough resources", "conflicted", False),
    (": possibly insufficient cpu", None, False),
])
def test_scheduling_evidence_is_case_specific(monkeypatch, detail, expected, visible):
    monkeypatch.setattr(knowledge, "search", lambda *_args, **_kwargs: [BACKGROUND])
    text = "Pod a FailedScheduling" + detail
    report = diagnosis.report_for_observations(1, text, [], 1, NOW, "case")
    assert bool(report["hypotheses"]) is visible
    if expected is None:
        assert report["candidate_assessments"] == []
        return
    item = next(item for item in report["candidate_assessments"] if item["candidate_id"] == "FailedScheduling")
    assert item["status"] == expected
    assert report["evidence"][0]["evidence_type"] == "general_background"
    for evidence in item["case_evidence"]:
        assert text[evidence["start"]:evidence["end"]] == evidence["source_text"]
        assert evidence["turn_id"] == 1 and evidence["line"] == 1


def test_multi_subject_followup_only_changes_the_matching_candidate(monkeypatch):
    monkeypatch.setattr(knowledge, "search", lambda *_args, **_kwargs: [BACKGROUND])
    first = diagnosis.report_for_observations(
        1, "Pod a FailedScheduling; Pod b FailedScheduling: Insufficient cpu", [], 1, NOW, "case",
    )
    assert [x["status"] for x in first["candidate_assessments"]] == ["case_supported", "background"]
    second = diagnosis.report_for_observations(
        1, "Pod a FailedScheduling: enough resources", first["observations"], 2, NOW, "case",
    )
    assert [x["status"] for x in second["candidate_assessments"]] == ["case_supported", "contradicted"]
    assert [x["subject"]["name"] for x in second["hypotheses"][0]["supports"]] == ["b"]
    assert first["candidate_assessments"][1]["status"] == "background"


def test_502_case_cue_does_not_invent_a_document_or_cause(monkeypatch):
    monkeypatch.setattr(knowledge, "search", lambda *_args, **_kwargs: [])
    report = diagnosis.report_for_observations(1, "HTTP 502 upstream connection failed", [], 1, NOW)
    assert report["status"] == "insufficient_evidence"
    assert not report["hypotheses"] and not report["candidate_assessments"]
    assert report["observations"][0]["case_details"][0]["relation"] == "support"


def test_independent_causes_and_specific_followups(monkeypatch):
    monkeypatch.setattr(knowledge, "search", lambda *_args, **_kwargs: [BACKGROUND])
    history = []
    reports = []
    for turn, text in enumerate([
        "Pod a FailedScheduling: Insufficient cpu and nodes didn't match Pod's node affinity/selector",
        "Pod a FailedScheduling",
        "Pod a FailedScheduling: CPU不足已经解除",
    ], 1):
        report = diagnosis.report_for_observations(1, text, history, turn, NOW, "case")
        history.extend(report["observations"])
        reports.append(report)
    assert {x["candidate_id"] for x in reports[0]["hypotheses"]} == {"node_selector", "FailedScheduling"}
    assert [x["status"] for x in reports[0]["candidate_assessments"]] == ["case_supported", "case_supported"]
    second, = reports[1]["candidate_assessments"]
    assert second["status"] == "background" and not second["case_evidence"]
    assert second["historical_case_evidence"][0]["turn_id"] == 1
    assert reports[2]["candidate_assessments"][0]["status"] == "contradicted"
    assert not reports[2]["hypotheses"]
