"""G-04 integration exercises the real interrupt, PostgreSQL saver and diagnosis Harness."""

from concurrent.futures import ThreadPoolExecutor
from time import sleep
from urllib.error import HTTPError
from uuid import uuid4

import pytest

import test_agent_harness as harness_test
from test_agent_harness import isolated, sandbox

pytestmark = pytest.mark.skipif(not harness_test.PROBE, reason="requires isolated PostgreSQL and Ollama")


def path(session=None, suffix="", base=1):
    prefix = f"/api/knowledge-bases/{base}/diagnosis-sessions"
    return prefix + (f"/{session['diagnosis_session_id']}" if session else "") + suffix


def start(port, description, case_id=None, base=1):
    created = harness_test.api(port, path(base=base), {"observation": description, "case_id": case_id})
    assert created["status"] == "ACTIVE"
    return harness_test.api(port, path(created, "/resume", base), {})


def send(port, session, text=None, *, kind="output", request_id=None):
    url = path(session, f"/checks/{session['check']['check_id']}", session["knowledge_base_id"])
    body = {"request_id": str(request_id or uuid4()), "kind": kind, "text": text}
    return harness_test.api(port, url, body)


def trace(port, session):
    return harness_test.api(port, path(session, "/trace", session["knowledge_base_id"]))


def candidates(session):
    return session["reports"][-1]["report"]["candidate_assessments"]


def assert_error(status, function, *args, **kwargs):
    with pytest.raises(HTTPError) as failure:
        function(*args, **kwargs)
    assert failure.value.code == status


def test_wait_survives_real_service_restart_and_active_deadline(sandbox):
    server, save = sandbox
    with server("g04-A-before", AGENT_TIMEOUT_SECONDS="2") as (port, old_worker, _):
        initial = start(port, "Pod prod/a CrashLoopBackOff")
        assert initial["status"] == "WAITING" and initial["wait_id"]
        assert "Reason" in initial["check"]["question"]
        assert initial["reports"][0]["report"]["evidence"]
        before = trace(port, initial)
        assert any(checkpoint["wait_ids"] for checkpoint in before["checkpoints"])
    sleep(2.05)
    assert old_worker.poll() is not None
    with server("g04-A-restarted", AGENT_TIMEOUT_SECONDS="4") as (port, new_worker, _):
        waiting = harness_test.api(port, path(initial))
        assert waiting == initial
        request = uuid4()
        changed = send(port, waiting, "Last State: Terminated\nReason: OOMKilled", request_id=request)
        assert new_worker.pid != old_worker.pid and changed["thread_id"] == waiting["thread_id"]
        assert changed["wait_id"] != initial["wait_id"] and changed["status"] == "WAITING"
        assert changed["reports"][0] == waiting["reports"][0]
        assert candidates(changed)[0]["candidate_id"] == "oom_termination"
        assert candidates(changed)[0]["status"] == "case_supported"
        assert "内存限制" in changed["check"]["question"] and "泄漏" not in candidates(changed)[0]["text"]
        replay = send(port, waiting, "Last State: Terminated\nReason: OOMKilled", request_id=request)
        assert replay == changed
        assert_error(409, send, port, waiting, "不同内容", request_id=request)
        assert_error(409, send, port, waiting, "Reason: OOMKilled")
        exported = trace(port, changed)
        assert len(exported["runs"]) == 2 and all(run["budget"]["timeout_seconds"] == 2 for run in exported["runs"])
        assert exported["runs"][0]["expires_at"] < exported["runs"][1]["expires_at"]
        assert all("diagnosis_report" not in run for run in exported["runs"])
        save("g04-A-restart-oom", initial=initial, final=changed, trace=exported,
             previous_pid=old_worker.pid, restored_pid=new_worker.pid)


def test_scheduling_conflict_and_current_cpu_counterevidence(sandbox):
    server, save = sandbox
    with server("g04-B-scheduling") as (port, _, _):
        initial = start(port, "Pod prod/a FailedScheduling")
        positive = send(port, initial, "Insufficient cpu", kind="affirmative")
        assert candidates(positive)[0]["status"] == "case_supported"
        assert "仍有该资源短缺" in positive["check"]["question"]
        final = send(port, positive, "CPU is now sufficient", kind="counter")
        assert candidates(final)[0]["status"] == "contradicted"
        assert candidates(final)[0]["historical_case_evidence"][0]["source_text"] == "Insufficient cpu"
        assert final["reports"][1] == positive["reports"][1]
        assert final["status"] == "COMPLETED"
        conflicted = start(port, "Pod prod/a FailedScheduling: Insufficient cpu and enough cpu")
        assert candidates(conflicted)[0]["status"] == "conflicted"
        assert conflicted["check"]["priority"] == 0 and "冲突" in conflicted["check"]["question"]
        save("g04-B-scheduling", initial=initial, positive=positive, final=final, conflicted=conflicted,
             trace=trace(port, final))


@pytest.mark.parametrize(("detail", "identifier", "question"), [
    ("unauthorized: authentication required", "image_auth", "凭据"),
    ("manifest unknown", "image_missing", "镜像及标签"),
    ("dial tcp: i/o timeout", "image_network", "DNS"),
])
def test_image_pull_branches_use_current_event(sandbox, detail, identifier, question):
    server, save = sandbox
    with server("g04-C-" + identifier) as (port, _, _):
        initial = start(port, "Pod prod/a ImagePullBackOff")
        report = send(port, initial, detail)
        assert candidates(report)[0]["status"] == "case_supported"
        assert candidates(report)[0]["candidate_id"] == identifier and question in report["check"]["question"]
        save("g04-C-" + identifier, initial=initial, final=report, trace=trace(port, report))


def test_scope_concurrent_input_and_case_history_remain_isolated(sandbox):
    server, save = sandbox
    with server("g04-K-scope") as (port, _, _):
        origin = "/api/knowledge-bases/1/diagnosis-cases"
        one = harness_test.api(port, origin, {"title":"G04 case A", "observation":"Pod prod/a CrashLoopBackOff"})
        two = harness_test.api(port, origin, {"title":"G04 case B", "observation":"Pod prod/b FailedScheduling"})
        first = start(port, "Pod prod/a CrashLoopBackOff", one["id"])
        second = start(port, "Pod prod/b FailedScheduling", two["id"])
        assert first["thread_id"] != second["thread_id"]
        assert_error(404, harness_test.api, port, path(first, base=2))
        assert_error(409, harness_test.api, port, path(second, f"/checks/{first['check']['check_id']}"),
                     {"request_id": str(uuid4()), "kind":"output", "text":"OOMKilled"})
        assert_error(422, send, port, first, "Pod prod/b OOMKilled")
        request = uuid4()
        with ThreadPoolExecutor() as pool:
            submissions = [pool.submit(send, port, first, "OOMKilled", request_id=request) for _ in range(2)]
            outcomes = []
            for response in submissions:
                try:
                    outcomes.append(response.result())
                except HTTPError as error:
                    assert error.code == 409
        assert len(outcomes) >= 1
        assert all(item == outcomes[0] for item in outcomes)
        final = harness_test.api(port, path(first))
        assert len(final["reports"]) == 2 and final["reports"][0]["report"]["observation_states"][0]["subject"]["name"] == "a"
        assert harness_test.api(port, f"/api/diagnosis-cases/{one['id']}")["runs"] == one["runs"]
        assert harness_test.api(port, path(second)) == second
        unqualified = start(port, "Pod a CrashLoopBackOff")
        narrowed = send(port, unqualified, "Pod prod/a OOMKilled")
        assert candidates(narrowed)[0]["supports"][0]["subject"]["namespace"] == "prod"
        save("g04-K-scope", accepted=final, other=second)


def test_skip_unknown_and_no_evidence_do_not_produce_false_cause(sandbox):
    server, save = sandbox
    with server("g04-K-unknown") as (port, _, _):
        first = start(port, "Pod prod/a CrashLoopBackOff")
        skipped = send(port, first, kind="skip")
        assert skipped["decisions"][-1]["status"] == "SKIPPED"
        assert skipped["budget"]["phases_reserved"] == 1 and len(skipped["reports"]) == 1
        assert skipped["check"] is None or skipped["check"]["check_id"] != first["check"]["check_id"]
        second = start(port, "Pod prod/a CrashLoopBackOff")
        uncertain = send(port, second, "可能 OOMKilled")
        assert uncertain["decisions"][-1]["status"] == "UNRESOLVED"
        assert not any(c["candidate_id"] == "oom_termination" for c in candidates(uncertain))
        far = start(port, "HTTP 502 Bad Gateway", base=2)
        unavailable = send(port, far, kind="unavailable")
        assert unavailable["status"] == "COMPLETED" and unavailable["decisions"][-1]["status"] == "UNAVAILABLE"
        assert not unavailable["reports"][-1]["report"]["hypotheses"]
        save("g04-K-unknown", skipped=skipped, uncertain=uncertain, unavailable=unavailable)


def test_phase_limit_expiry_and_user_cancel_are_enforced(sandbox):
    server, save = sandbox
    with server("g04-K-quotas", DIAGNOSTIC_SESSION_MAX_PHASES="2") as (port, _, _):
        first = start(port, "Pod prod/a CrashLoopBackOff")
        final = send(port, first, "OOMKilled")
        assert final["status"] == "COMPLETED" and final["reason"] == "phase_budget_exhausted"
        assert final["budget"]["phases_reserved"] == 2 and final["budget"]["remaining"]["max_steps"] == 0
        assert_error(409, send, port, first, "OOMKilled")
        waiting = start(port, "Pod prod/a FailedScheduling")
        cancelled = harness_test.api(port, path(waiting, "/close/cancel"), {})
        assert cancelled["status"] == "CANCELLED"
        assert_error(409, send, port, waiting, "Insufficient cpu")
        assert harness_test.api(port, path(waiting, "/resume"), {}) == cancelled
    with server("g04-K-expiry", DIAGNOSTIC_SESSION_EXPIRY_SECONDS="2") as (port, _, _):
        expiring = start(port, "Pod prod/a CrashLoopBackOff")
        assert expiring["status"] == "WAITING"
        sleep(2.05)
        expired = harness_test.api(port, path(expiring))
        assert expired["status"] == "EXPIRED"
        assert_error(409, send, port, expiring, "OOMKilled")
        save("g04-K-quotas", limited=final, expired=expired, cancelled=cancelled)


def test_accepted_input_recovers_after_process_exits_inside_phase(sandbox):
    server, save = sandbox
    with server("g04-K-before-fault") as (port, _, _):
        waiting = start(port, "Pod prod/a CrashLoopBackOff")
    request = uuid4()
    with server("g04-K-crashing", point="after_checkpoint", tool_name="extract_observations") as (port, process, marker):
        with pytest.raises(OSError):
            send(port, waiting, "OOMKilled", request_id=request)
        assert process.wait(timeout=8) == 73
        assert marker.exists()
    with server("g04-K-recovered") as (port, _, _):
        active = harness_test.api(port, path(waiting))
        assert active["status"] == "ACTIVE"
        finished = harness_test.api(port, path(waiting,"/resume"), {})
        assert len(finished["reports"]) == 2 and candidates(finished)[0]["candidate_id"] == "oom_termination"
        run_trace = trace(port, finished)
        assert len(run_trace["runs"]) == 2 and run_trace["runs"][1]["recovery_count"] == 1
        assert send(port, waiting, "OOMKilled", request_id=request) == finished
        save("g04-K-accepted-process-fault", active=active, final=finished, trace=run_trace)
