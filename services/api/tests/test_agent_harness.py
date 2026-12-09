"""G-02 integration tests using an explicitly prepared isolated PostgreSQL and real API processes."""

import json
import os
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

ROOT = Path(__file__).resolve().parents[1]
CRASH = "Pod prod/a CrashLoopBackOff"
PROBE = os.getenv("G02_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not PROBE, reason="requires explicitly prepared isolated G-02 PostgreSQL and Ollama")


def api(port, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = Request(f"http://127.0.0.1:{port}{path}", data=data, headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=45) as response:
        return json.load(response)


def path(run=None, action=None, base=1):
    url = f"/api/knowledge-bases/{base}/agent-runs"
    return url + (f"/{run['run_id']}" if run else "") + (f"/{action}" if action else "")


def create(port, text=CRASH, base=1, case_id=None):
    return api(port, path(base=base), {"observation": text, "case_id": case_id})


def advance(port, run, one_step=False):
    return api(port, path(run, "resume", run["knowledge_base_id"]), {"version": run["version"], "one_step": one_step})


def tool(run, name):
    return next(row for row in run["tool_records"] if row["tool_name"] == name)


def check_budget(run, steps, tools, retrievals):
    assert (run["steps"], run["tools"], run["retrievals"]) == (steps, tools, retrievals)
    for usage, maximum in (("steps","max_steps"), ("tools","max_tools"), ("retrievals","max_retrievals")):
        assert run["remaining_budget"][usage] == run["budget"][maximum] - run[usage]


@pytest.fixture(scope="module")
def isolated():
    from devflow_rag import agent_harness
    from devflow_rag.core.config import get_settings
    from sqlalchemy.engine import make_url

    port = make_url(PROBE).port
    assert make_url(PROBE).host in {"127.0.0.1", "localhost"} and port not in {5432, 5433, None}
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DATABASE_URL", PROBE)
        get_settings.cache_clear()
        with agent_harness.connect() as conn:
            names = conn.execute("SELECT name FROM public.knowledge_bases WHERE id IN (1,2) ORDER BY id").fetchall()
            assert [row["name"] for row in names] == ["G02 Kubernetes fixture", "G02 Empty fixture"]
        yield
    get_settings.cache_clear()


@pytest.fixture
def sandbox(isolated, tmp_path):
    artifact_dir = Path(os.getenv("G02_ARTIFACT_DIR", tmp_path))
    artifact_dir.mkdir(parents=True, exist_ok=True)

    def save(name, **evidence):
        (artifact_dir / f"{name}.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")

    @contextmanager
    def server(name, *, point="", tool_name="", action="exit", **settings):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        marker = artifact_dir / f"{name}-fault.json"
        if marker.exists():
            marker.unlink()
        env = dict(os.environ, PYTHONPATH="src", DATABASE_URL=PROBE,
                   G02_FAULT_POINT=point, G02_FAULT_TOOL=tool_name, G02_FAULT_ACTION=action,
                   G02_FAULT_MARKER=str(marker), AGENT_TIMEOUT_SECONDS="120", AGENT_MAX_CHAT_CALLS="0",
                   NO_PROXY="localhost,127.0.0.1", no_proxy="localhost,127.0.0.1")
        env.update(settings)
        with (artifact_dir / f"{name}-server.log").open("w") as log:
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(port)], cwd=ROOT,
                                       env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                end = monotonic() + 10
                while True:
                    try:
                        api(port, "/health")
                        break
                    except (OSError, HTTPError):
                        if monotonic() > end or process.poll() is not None:
                            raise RuntimeError(f"Isolated API {name} did not start")
                        sleep(.025)
                yield port, process, marker
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=6)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=6)
    return server, save


def test_postgres_setup_and_completed_run(sandbox):
    from devflow_rag import agent_harness
    agent_harness.setup()
    with agent_harness.connect() as conn:
        tables = {item["tablename"] for item in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='agent_checkpoint'").fetchall()}
    assert {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations", "runs", "tool_calls"} <= tables
    server, save = sandbox
    with server("A-normal") as (port, _, _):
        created = create(port)
        final = advance(port, created)
        assert created["checkpoint_id"] is None
        assert final["status"] == "COMPLETED" and final["checkpoint_id"] and final["diagnosis_report"]["evidence"]
        assert final["run_id"] == created["run_id"] and final["thread_id"] == created["thread_id"]
        check_budget(final, 7, 3, 1)
        assert api(port, path(final))["diagnosis_report"] == final["diagnosis_report"]
        assert tool(final, "get_document_evidence")["result_reference"]
        save("A-normal", before=created, final=final, checkpoint_tables=sorted(tables))


@pytest.mark.parametrize(("label", "phase", "name", "attempts", "reuses", "counts"), [
    ("B-checkpoint-kill", "after_checkpoint", "retrieve_knowledge", 1, 0, (7, 3, 1)),
    ("C-tool-window", "before_tool_commit", "search_knowledge", 2, 0, (7, 4, 2)),
    ("B2-search-commit", "after_tool_commit", "search_knowledge", 1, 1, (7, 3, 1)),
    ("B3-evidence-commit", "after_tool_commit", "get_document_evidence", 1, 1, (7, 3, 1)),
])
def test_process_exit_resume_reuses_checkpoint_and_tool_journal(sandbox, label, phase, name, attempts, reuses, counts):
    server, save = sandbox
    with server(label, point=phase, tool_name=name) as (port, process, marker):
        created = create(port)
        with pytest.raises((OSError, HTTPError)):
            advance(port, created)
        assert process.wait(timeout=5) == 73
        fault = json.loads(marker.read_text())
        assert fault["run_id"] == created["run_id"]
    with server(label + "-restarted") as (port, process, _):
        stopped = api(port, path(created))
        assert stopped["status"] == "RECOVERABLE" and stopped["checkpoint_id"]
        final = advance(port, stopped)
        assert final["status"] == "COMPLETED" and final["diagnosis_report"]["evidence"]
        assert final["run_id"] == stopped["run_id"] and final["thread_id"] == created["thread_id"]
        assert final["attempt_id"] != stopped["attempt_id"] and final["recovery_count"] == 1
        expected_tool = "search_knowledge" if name == "retrieve_knowledge" else name
        assert tool(final, expected_tool)["attempt_count"] == attempts
        assert tool(final, expected_tool)["reuse_count"] == reuses
        check_budget(final, *counts)
        if phase == "after_checkpoint":
            check_budget(stopped, 4, 2, 1)
            assert stopped["next_node"] == "verify_evidence"
        assert final["trace"][:len(stopped["trace"])] == stopped["trace"]
        assert final["remaining_budget"]["seconds"] <= stopped["remaining_budget"]["seconds"]
        assert final["expires_at"] == created["expires_at"]
        replay = advance(port, stopped)
        assert replay == final
        save(label, fault=fault, restarted_pid=process.pid, before=stopped, final=final)


def test_live_pause_and_concurrent_resume_are_exclusive(sandbox):
    server, save = sandbox
    with server("D-concurrent", point="after_checkpoint", tool_name="extract_observations", action="wait") as (port, _, marker):
        created = create(port)
        with ThreadPoolExecutor() as pool:
            running = pool.submit(advance, port, created)
            for _ in range(200):
                if marker.exists():
                    break
                sleep(.02)
            assert marker.exists()
            live = api(port, path(created))
            assert live["status"] == "RUNNING" and live["checkpoint_id"]
            with pytest.raises(HTTPError) as conflict:
                advance(port, live)
            assert conflict.value.code == 409
            pausing = api(port, path(live,"pause"), {"version": live["version"]})
            assert pausing["status"] == "RUNNING" and pausing["pause_requested"]
            paused = running.result(timeout=15)
        assert paused["status"] == "INTERRUPTED" and paused["steps"] == 1
        with pytest.raises(HTTPError) as stale:
            advance(port, created)
        assert stale.value.code == 409
        final = advance(port, paused)
        replay = advance(port, paused)
        assert final["status"] == "COMPLETED"
        assert [ev["reason"] for ev in replay["lifecycle"]].count("report_committed") == 1
        assert replay["diagnosis_report"] == final["diagnosis_report"]
        check_budget(final, 7, 3, 1)
        save("D-concurrent", before=live, pause=paused, final=final, conflicts=[409,409])


def test_restart_does_not_reset_expired_budget(sandbox):
    server, save = sandbox
    with server("E-budget", AGENT_TIMEOUT_SECONDS="0.6") as (port, _, _):
        started = create(port)
        paused = advance(port, started, one_step=True)
        assert paused["status"] == "INTERRUPTED"
        sleep(.65)
        before = api(port, path(paused))
    with server("E-budget-restarted") as (port, _, _):
        final = advance(port, before)
        assert final["termination_reason"] == "time_budget" and final["expires_at"] == paused["expires_at"]
        assert final["tools"] == paused["tools"] and final["retrievals"] == 0
        assert final["remaining_budget"]["seconds"] == 0 and not final["diagnosis_report"]["evidence"]
        save("E-budget", before=before, final=final)


def test_two_concurrent_resumes_of_interrupted_run(sandbox):
    server, save = sandbox
    with server("D2-recovery-race", point="after_checkpoint", tool_name="reduce_observations", action="wait") as (port, _, marker):
        previous = advance(port, create(port), one_step=True)
        assert previous["status"] == "INTERRUPTED"
        with ThreadPoolExecutor() as pool:
            first = pool.submit(advance, port, previous)
            for _ in range(200):
                if marker.exists():
                    break
                sleep(.02)
            assert marker.exists()
            with pytest.raises(HTTPError) as second:
                advance(port, previous)
            assert second.value.code == 409
            final = first.result(timeout=15)
        assert final["attempts"] == 2
        assert [ev["reason"] for ev in final["lifecycle"]].count("report_committed") == 1
        check_budget(final, 7, 3, 1)
        save("D2-recovery-race", before=previous, final=final, rejected_status=409)


def test_final_checkpoint_survives_exit_before_report_commit(sandbox):
    server, save = sandbox
    with server("D3-report-window", point="after_checkpoint", tool_name="build_report") as (port, process, marker):
        created = create(port)
        with pytest.raises(OSError):
            advance(port, created)
        assert process.wait(timeout=5) == 73
        fault = json.loads(marker.read_text())
    with server("D3-report-restarted") as (port, process, _):
        before = api(port, path(created))
        assert before["status"] == "RECOVERABLE" and not before["next_node"] and not before["diagnosis_report"]
        final = advance(port, before)
        assert final["status"] == "COMPLETED" and final["diagnosis_report"]["evidence"]
        assert final["trace"] == before["trace"]
        assert advance(port, before) == final
        assert [ev["reason"] for ev in final["lifecycle"]].count("report_committed") == 1
        save("D3-report-window", fault=fault, restarted_pid=process.pid, before=before, final=final)


def test_case_and_library_scope_and_no_evidence_after_recovery(sandbox):
    server, save = sandbox
    with server("F-scoped") as (port, _, _):
        incident = "/api/knowledge-bases/1/diagnosis-cases"
        case_a = api(port, incident, {"title": "G02 scope A", "observation": CRASH})
        case_b = api(port, incident, {"title": "G02 scope B", "observation": "Pod prod/b FailedScheduling"})
        run_a = create(port, "Pod prod/a 不再出现 CrashLoopBackOff。", case_id=case_a["id"])
        paused_a = advance(port, run_a, one_step=True)
        run_b = create(port, case_id=case_b["id"])
        assert run_a["thread_id"] != run_b["thread_id"] and run_a["case_id"] != run_b["case_id"]
        with pytest.raises(HTTPError) as crossed:
            create(port, base=2, case_id=case_a["id"])
        assert crossed.value.code == 404
        with pytest.raises(HTTPError) as crossed:
            api(port, path(run_a, base=2))
        assert crossed.value.code == 404
        case_path = f"/api/diagnosis-cases/{case_a['id']}"
        newest = api(port, case_path + "/runs", {"observation": "Pod prod/a ImagePullBackOff", "expected_revision": 1})
        final_a = advance(port, paused_a)
        assert final_a["turn_id"] == 2 and api(port, case_path)["runs"] == newest["runs"]
        assert not final_a["diagnosis_report"]["hypotheses"]
        assert api(port, path(run_b))["status"] == "CREATED"
        empty = create(port, "HTTP 502 upstream connection failed", base=2)
        paused = advance(port, empty, one_step=True)
    with server("F-scoped-restarted") as (port, _, _):
        final = advance(port, paused)
        assert final["retrievals"] == 2 and final["termination_reason"] == "missing_information"
        assert final["diagnosis_report"]["follow_up"] and not final["diagnosis_report"]["hypotheses"]
        save("F-no-evidence", before=paused, final=final)


def test_missing_checkpoint_fails_safely_without_restarting(sandbox):
    from devflow_rag import agent_harness
    server, save = sandbox
    with server("G-corrupt") as (port, _, _):
        paused = advance(port, create(port), one_step=True)
        with agent_harness.connect() as conn:
            conn.execute("DELETE FROM checkpoints WHERE thread_id=%s", (paused["thread_id"],))
        final = advance(port, paused)
        assert final["status"] == "FAILED" and final["termination_reason"] == "execution_or_checkpoint_invalid"
        assert final["tools"] == paused["tools"] and not final["diagnosis_report"]
        save("G-corrupt", before=paused, final=final)


if __name__ == "__main__":
    import uvicorn
    from devflow_rag import agent_harness
    from devflow_rag.main import app

    point, tool_name = os.environ["G02_FAULT_POINT"], os.environ["G02_FAULT_TOOL"]
    marker = Path(os.environ["G02_FAULT_MARKER"])

    def apply_fault(stage, name, run_id):
        if stage != point or name != tool_name or marker.exists():
            return
        with marker.open("w") as handle:
            json.dump({"pid": os.getpid(), "point": stage, "tool_or_node": name, "run_id": run_id}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        if os.environ["G02_FAULT_ACTION"] == "wait":
            sleep(1.0)
        else:
            os._exit(73)

    agent_harness.fault_hook = apply_fault
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]))
