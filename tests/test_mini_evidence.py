"""Local fake-model checks for evidence, abandonment and process shutdown."""
import contextlib
import http.client
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import runner
import grading
from proxy import LoggingProxy

ROOT = Path(__file__).resolve().parents[1]
MINI_PY = ROOT / ".venv-mini/bin/python"


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


@contextlib.contextmanager
def model_server(stall=False, fail=False, content=None, delay_s=0, stall_first=False, continuous=False):
    state = {"calls": 0, "active": 0, "max_active": 0, "cancelled": threading.Event()}
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            with lock:
                state["calls"] += 1
                call_number = state["calls"]
                state["active"] += 1
                state["max_active"] = max(state["active"], state["max_active"])
            try:
                self.send_response(200)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()

                def send(obj):
                    payload = json.dumps(obj).encode() + b"\n"
                    self.wfile.write(b"%X\r\n" % len(payload) + payload + b"\r\n")
                    self.wfile.flush()

                if stall and (not stall_first or call_number == 1):
                    try:
                        send({"message": {"thinking": "still working"}, "done": False})
                        if continuous:
                            while True:
                                time.sleep(0.05)
                                send({"message": {"thinking": "still working"}, "done": False})
                        else:
                            self.connection.settimeout(140)
                            assert self.connection.recv(1) == b""
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    with lock:
                        state["active"] -= 1
                    state["cancelled"].set()
                    self.close_connection = True
                    return
                if delay_s:
                    deadline = time.monotonic() + delay_s
                    while time.monotonic() < deadline:
                        send({"message": {"thinking": "still working"}, "done": False})
                        time.sleep(0.05)
                assert request["stream"] is True
                send({"message": {"content": content or "```bash\nprintf READY > output.txt; echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT\n```"}, "done": False})
                if fail:
                    send({"error": "fake generation failed"})
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                    return
                send({"message": {"content": ""}, "done": True, "prompt_eval_count": 11, "eval_count": 7})
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
            finally:
                if not stall:
                    with lock:
                        state["active"] -= 1

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    proxy = LoggingProxy(f"http://127.0.0.1:{server.server_port}", 0)
    proxy.request_settings = {"temperature": 0.6}
    proxy.start()
    url = f"http://127.0.0.1:{proxy._server.server_port}"
    try:
        yield proxy, url, state
    finally:
        proxy.cancel_in_flight()
        proxy.stop()
        server.shutdown()
        server.server_close()
        thread.join(2)


def mini_env(workspace):
    return dict(
        os.environ,
        MSWEA_SILENT_STARTUP="1",
        MSWEA_GLOBAL_CONFIG_DIR=str(workspace / "mini-config"),
        LITELLM_LOCAL_MODEL_COST_MAP="True",
    )


@pytest.mark.parametrize("native", [True, False])
def test_abandoned_request_cancels_and_fences_retry(tmp_path, native):
    with model_server(stall=True, stall_first=True) as (proxy, url, state):
        proxy.native_settings = native
        proxy.retain_mini_evidence(tmp_path, "original task")
        body = json.dumps({"model": "fake", "messages": [], "stream": False})
        port = int(url.rsplit(":", 1)[1])
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=0.2)
        client.request("POST", "/v1/chat/completions", body, {"Content-Type": "application/json"})
        response = client.getresponse()
        with pytest.raises(TimeoutError):
            response.read()
        response.close()
        client.close()
        retry = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        retry.request("POST", "/v1/chat/completions", body, {"x-stainless-retry-count": "1"})
        retry_response = retry.getresponse()
        assert retry_response.status == 409
        assert json.loads(retry_response.read())["error"]["code"] == "cell_cancelled"
        retry.close()
        assert state["cancelled"].wait(2)
        assert state["calls"] == 1
        assert state["max_active"] == 1
        assert state["active"] == 0
        cancellation = next(e for e in records(tmp_path / "mini_requests.jsonl") if e["event"] == "cell_cancelled")
        assert cancellation["reason"] == "client_abandoned"
        assert cancellation["original_error_type"] == "ClientDisconnect"
        proxy.metrics.reset()
        next_cell = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        next_body = body if native else json.dumps({"model": "fake", "messages": [], "stream": True})
        next_cell.request("POST", "/v1/chat/completions", next_body, {"Content-Type": "application/json"})
        recovered = next_cell.getresponse()
        assert recovered.status == 200
        recovered_body = recovered.read()
        if native:
            assert json.loads(recovered_body)["usage"]["completion_tokens"] == 7
        else:
            assert any(json.loads(line).get("eval_count") == 7 for line in recovered_body.splitlines())
        next_cell.close()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            completed = [
                e for e in records(tmp_path / "mini_requests.jsonl")
                if e["event"] == "request_end" and e["request_id"] == 3
            ]
            if completed:
                break
            time.sleep(0.01)
        assert completed
        proxy.finish_mini_evidence()
        assert state["calls"] == 2
    events = records(tmp_path / "mini_requests.jsonl")
    assert not any(e["event"] == "upstream_socket_error" for e in events)
    starts = [e for e in events if e["event"] == "request_start"]
    assert starts[1]["retry_of"] == starts[0]["request_id"]
    assert starts[1]["client_retry"] == "1"
    assert any("still working" in e.get("sample", "") for e in events)
    ends = [e for e in events if e["event"] == "request_end"]
    assert ends[0]["state"] == "cancelled" and ends[0]["usage"] is None
    assert ends[-1]["state"] == "complete" and ends[-1]["usage"] == [11, 7]
    assert (tmp_path / "mini_prompt.txt").read_text() == "original task"


@pytest.mark.parametrize("native", [True, False])
def test_stalled_name_resolution_does_not_hold_evidence_cleanup(
    tmp_path, monkeypatch, native
):
    with model_server() as (proxy, url, state):
        proxy.native_settings = native
        proxy.upstream_host = "stalled.invalid"
        proxy.retain_mini_evidence(tmp_path, "connect timeout task")
        resolving = threading.Event()
        release_resolver = threading.Event()
        real_getaddrinfo = socket.getaddrinfo

        def stalled_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
            if host == "stalled.invalid":
                resolving.set()
                assert release_resolver.wait(3)
                host = "127.0.0.1"
            return real_getaddrinfo(host, port, family, type, proto, flags)

        monkeypatch.setattr(socket, "getaddrinfo", stalled_getaddrinfo)

        def send_request():
            client = http.client.HTTPConnection("127.0.0.1", int(url.rsplit(":", 1)[1]), timeout=3)
            try:
                client.request(
                    "POST", "/v1/chat/completions",
                    json.dumps({"model": "fake", "messages": [], "stream": False}),
                )
                client.getresponse()
            except (OSError, http.client.HTTPException):
                pass
            finally:
                client.close()

        request = threading.Thread(target=send_request)
        request.start()
        retry = None
        cleanup = None
        try:
            assert resolving.wait(2)
            retry = http.client.HTTPConnection(
                "127.0.0.1", int(url.rsplit(":", 1)[1]), timeout=3
            )
            retry.request(
                "POST", "/v1/chat/completions",
                json.dumps({"model": "fake", "messages": [], "stream": False}),
                {"x-stainless-retry-count": "1"},
            )
            deadline = time.monotonic() + 2
            while True:
                starts = [
                    event for event in records(tmp_path / "mini_requests.jsonl")
                    if event["event"] == "request_start"
                ]
                if len(starts) == 2:
                    break
                assert time.monotonic() < deadline
                time.sleep(0.01)

            cleanup = threading.Thread(target=proxy.finish_mini_evidence)
            cleanup.start()
            cleanup.join(1)
            cleanup_finished = not cleanup.is_alive()
            resolver_still_blocked = not release_resolver.is_set()
            events_while_blocked = records(tmp_path / "mini_requests.jsonl")
            blocked_starts = [
                event for event in events_while_blocked
                if event["event"] == "request_start"
            ]
            blocked_ends = [
                event for event in events_while_blocked
                if event["event"] == "request_end"
            ]
            assert cleanup_finished
            assert resolver_still_blocked
            assert len(blocked_starts) == len(blocked_ends) == 2
            assert blocked_starts[1]["retry_of"] == blocked_starts[0]["request_id"]
            assert blocked_starts[1]["client_retry"] == "1"
            assert {event["request_id"] for event in blocked_ends} == {
                event["request_id"] for event in blocked_starts
            }
            assert all(event["state"] == "cancelled" for event in blocked_ends)
            assert all(event["usage"] is None for event in blocked_ends)
        finally:
            release_resolver.set()
        request.join(2)
        if cleanup is not None:
            cleanup.join(2)
        assert not request.is_alive()
        response = retry.getresponse()
        assert response.status == 409
        assert json.loads(response.read())["error"]["code"] == "cell_cancelled"
        retry.close()
        assert state["calls"] == 0
        events = records(tmp_path / "mini_requests.jsonl")
        starts = [event for event in events if event["event"] == "request_start"]
        ends = [event for event in events if event["event"] == "request_end"]
        assert len(starts) == len(ends) == 2
        assert len({event["request_id"] for event in ends}) == 2
        assert all(event["state"] == "cancelled" for event in ends)
        assert all(event["usage"] is None for event in ends)


def test_agent_deadline_retains_partial_request(tmp_path):
    with model_server(stall=True, continuous=True) as (proxy, url, state):
        proxy.retain_mini_evidence(tmp_path, "deadline task")
        script = tmp_path / "client.py"
        script.write_text(
            "import urllib.request\n"
            f"urllib.request.urlopen(urllib.request.Request({url + '/v1/chat/completions'!r}, "
            "data=b'{\"model\":\"fake\",\"messages\":[],\"stream\":false}', "
            "headers={'Content-Type':'application/json'})).read()\n"
        )
        outcome, _ = runner._run_harness([sys.executable, str(script)], dict(os.environ), tmp_path, 0.5)
        proxy.finish_mini_evidence()
        assert outcome == "timeout"
        assert state["cancelled"].wait(2)
    events = records(tmp_path / "mini_requests.jsonl")
    assert any(e["event"] == "response_partial" for e in events)
    assert events[-1]["event"] == "request_end"
    assert events[-1]["usage"] is None
    assert json.loads((tmp_path / "mini_process.json").read_text())["outcome"] == "timeout"
    assert runner._metric_fields(proxy.metrics.snapshot()) == {}


def test_agent_deadline_wins_over_a_ready_cancellation_fence(tmp_path):
    script = tmp_path / "client.py"
    script.write_text("import time\ntime.sleep(5)\n")

    outcome, _ = runner._run_harness(
        [sys.executable, str(script)],
        dict(os.environ),
        tmp_path,
        0.15,
        cancel_check=lambda: (time.sleep(0.2) or True),
    )

    assert outcome == "timeout"


def test_completed_child_is_not_timed_out_after_deadline(tmp_path, monkeypatch):
    class CompletedProcess:
        pid = 1
        returncode = 0

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            return self.returncode

    clock_values = iter([10.0, 11.1])
    monkeypatch.setattr(runner.time, "monotonic", lambda: next(clock_values))
    monkeypatch.setattr(
        runner.subprocess,
        "Popen",
        lambda *args, **kwargs: CompletedProcess(),
    )
    monkeypatch.setattr(grading, "kill_process_group", lambda proc: proc.wait())
    script = tmp_path / "client.py"
    script.write_text("pass\n")

    outcome, _ = runner._run_harness(
        [sys.executable, str(script)],
        dict(os.environ),
        tmp_path,
        1,
        cancel_check=lambda: False,
    )

    assert outcome == "ok"


def test_recorded_request_timeout_survives_fenced_shutdown(tmp_path, monkeypatch):
    (tmp_path / "mini_prompt.txt").write_text("request timeout task")
    lifecycle = tmp_path / "mini_lifecycle.jsonl"
    lifecycle.touch()
    script = tmp_path / "client.py"
    script.write_text("import time\ntime.sleep(5)\n")
    kill_process_group = grading.kill_process_group

    def record_timeout_then_kill(proc):
        with lifecycle.open("a") as stream:
            stream.write(json.dumps({"event": "request_timeout", "time": time.time()}) + "\n")
        kill_process_group(proc)

    monkeypatch.setattr(grading, "kill_process_group", record_timeout_then_kill)

    outcome, _ = runner._run_harness(
        [sys.executable, str(script)],
        dict(os.environ),
        tmp_path,
        5,
        cancel_check=lambda: True,
    )

    assert outcome == "request_timeout"
    assert json.loads((tmp_path / "mini_process.json").read_text())["outcome"] == "request_timeout"


# Intent: "move the existing kill into the protected wait path" (deferred review
# finding interrupt-can-leave-fenced-mini-running): Ctrl-C after the fence is
# seen but before mini is signalled must not leave mini running.
def test_interrupt_before_the_fence_kill_leaves_no_child_running(tmp_path, monkeypatch):
    script = tmp_path / "client.py"
    script.write_text("import time\ntime.sleep(60)\n")
    kill_process_group = grading.kill_process_group
    children = []

    def interrupt_first_kill(proc):
        children.append(proc)
        if len(children) == 1:
            raise KeyboardInterrupt
        kill_process_group(proc)

    monkeypatch.setattr(grading, "kill_process_group", interrupt_first_kill)

    try:
        with pytest.raises(KeyboardInterrupt):
            runner._run_harness(
                [sys.executable, str(script)],
                dict(os.environ),
                tmp_path,
                30,
                cancel_check=lambda: True,
            )
        assert children[0].poll() is not None
    finally:
        if children:
            kill_process_group(children[0])


@pytest.mark.skipif(not MINI_PY.exists(), reason="optional mini environment is not installed")
@pytest.mark.parametrize("delay", [False, True])
def test_real_mini_immediate_submit_exits_and_grades(tmp_path, delay):
    with model_server() as (proxy, url, state):
        proxy.retain_mini_evidence(tmp_path, "Write output.txt containing READY, then submit.")
        argv = [str(MINI_PY), str(ROOT / "harnesses/mini_entry.py"), "fake", url, "Write output.txt containing READY, then submit."]
        if delay:
            wrapper = tmp_path / "delay.py"
            wrapper.write_text(
                "import runpy, threading, time, sys\n"
                "from minisweagent.agents.default import DefaultAgent\n"
                "original = DefaultAgent.run\n"
                "def controlled_linger():\n    time.sleep(2)\n"
                "def delayed_run(self, *a, **kw):\n"
                "    result = original(self, *a, **kw)\n"
                "    threading.Thread(target=controlled_linger, name='controlled-shutdown-delay').start()\n"
                "    return result\n"
                "DefaultAgent.run = delayed_run\n"
                f"sys.argv = {argv[1:]!r}\n"
                f"runpy.run_path({argv[1]!r}, run_name='__main__')\n"
            )
            argv = [str(MINI_PY), str(wrapper)]
        outcome, detail = runner._run_harness(argv, mini_env(tmp_path), tmp_path, 25)
        proxy.finish_mini_evidence()
        assert outcome == "ok", detail + (tmp_path / "harness_stderr.txt").read_text()
        assert state["calls"] == 1
    timing = json.loads((tmp_path / "mini_process.json").read_text())
    assert 0 <= timing["submission_to_exit_s"] < 5
    if delay:
        assert timing["submission_to_exit_s"] >= 1.8
        assert "controlled_linger" in (tmp_path / "mini_stacks.txt").read_text()
    else:
        assert timing["submission_to_exit_s"] < 3
    events = records(tmp_path / "mini_lifecycle.jsonl")
    assert {e["event"] for e in events} >= {"submitted", "agent_returned", "python_exit"}
    if delay:
        observed = next(e for e in events if e["event"] == "thread_exit_observed" and e["name"] == "controlled-shutdown-delay")
        assert observed["time"] - timing["submitted"] >= 1.8
    # Run a real grader against the submitted artifact, never transcript text.
    grader = tmp_path / "grade.py"
    grader.write_text("import json,sys\nfrom pathlib import Path\nassert (Path(sys.argv[1])/'output.txt').read_text() == 'READY'\nprint(json.dumps({'status':'pass','failure_reason':''}))\n")
    task = grading.Task("toy", "", ["output.txt"], 5, [], tmp_path)
    verdict = grading.grade(task, tmp_path)
    assert verdict.status == "pass"
    assert json.loads((tmp_path / "grader_stdout.txt").read_text())["status"] == "pass"


@pytest.mark.skipif(not MINI_PY.exists(), reason="optional mini environment is not installed")
def test_real_mini_request_timeout_is_preserved_without_replacement(tmp_path):
    """Exercise installed LiteLLM/OpenAI and mini at the request-timeout boundary."""
    with model_server(stall=True) as (proxy, url, state):
        proxy.retain_mini_evidence(tmp_path, "slow task")
        argv = [str(MINI_PY), str(ROOT / "harnesses/mini_entry.py"), "fake", url, "slow task"]
        env = mini_env(tmp_path)
        env["EVAL_MINI_REQUEST_TIMEOUT_S"] = "1"
        env["MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT"] = "10"
        outcome, _ = runner._run_harness(argv, env, tmp_path, 10)
        proxy.finish_mini_evidence()
        assert outcome == "request_timeout"
        assert state["cancelled"].wait(2)
        assert state["calls"] == 1
        assert state["max_active"] == 1
        assert state["active"] == 0
    events = records(tmp_path / "mini_requests.jsonl")
    starts = [e for e in events if e["event"] == "request_start"]
    assert len(starts) == 1
    abandoned = next(e for e in events if e["event"] == "client_abandoned")
    assert 0.9 <= abandoned["time"] - starts[0]["time"] <= 1.6
    assert all(e["usage"] is None for e in events if e["event"] == "request_end")
    lifecycle = records(tmp_path / "mini_lifecycle.jsonl")
    timeout = next(e for e in lifecycle if e["event"] == "request_timeout")
    assert timeout["limit_s"] == 1
    assert json.loads((tmp_path / "mini_trajectory.json").read_text())
    timing = json.loads((tmp_path / "mini_process.json").read_text())
    assert timing["outcome"] == "request_timeout"
    assert timing["process_exit"] - timing["started"] < 5


@pytest.mark.skipif(not MINI_PY.exists(), reason="optional mini environment is not installed")
def test_real_mini_configured_client_timeout_abandons_delayed_response(tmp_path):
    """A complete reply before the configured timeout still reaches mini."""
    with model_server(delay_s=1.8) as (proxy, url, state):
        proxy.retain_mini_evidence(tmp_path, "slow task")
        argv = [str(MINI_PY), str(ROOT / "harnesses/mini_entry.py"), "fake", url, "slow task"]
        env = mini_env(tmp_path)
        env["EVAL_MINI_REQUEST_TIMEOUT_S"] = "3"
        outcome, _ = runner._run_harness(argv, env, tmp_path, 10)
        proxy.finish_mini_evidence()
        assert outcome == "ok"
        assert state["calls"] == 1
        assert state["max_active"] == 1
        assert state["active"] == 0
    events = records(tmp_path / "mini_requests.jsonl")
    start = next(e for e in events if e["event"] == "request_start")
    ends = [e for e in events if e["event"] == "request_end"]
    assert len(ends) == 1 and ends[0]["state"] == "complete"
    assert ends[0]["usage"] == [11, 7]
    assert (tmp_path / "output.txt").read_text() == "READY"
    assert 1.8 <= ends[0]["time"] - start["time"] <= 3


def test_retention_is_bounded_without_truncating_complete_response(tmp_path):
    content = "x" * 50000
    with model_server(content=content) as (proxy, url, state):
        proxy.retain_mini_evidence(tmp_path, "bounded evidence task")
        for _ in range(9):
            client = http.client.HTTPConnection("127.0.0.1", int(url.rsplit(":", 1)[1]), timeout=3)
            client.request("POST", "/v1/chat/completions", json.dumps({"model": "fake", "messages": [], "stream": False}))
            result = json.loads(client.getresponse().read())
            assert result["choices"][0]["message"]["content"] == content
            assert result["usage"]["completion_tokens"] == 7
            client.close()
        proxy.finish_mini_evidence()
        assert state["calls"] == 9
    events = records(tmp_path / "mini_requests.jsonl")
    samples = [e for e in events if e["event"] == "response_partial"]
    assert sum(len(e["sample"].encode()) for e in samples) <= 32768
    assert (tmp_path / "mini_requests.jsonl").stat().st_size < 50000


def test_partial_native_evidence_does_not_change_error_classification(tmp_path):
    # Mini still gets complete responses. Evidence of partial upstream text
    # must not turn an undelivered failed request into a scored model answer.
    with model_server(fail=True) as (proxy, url, _):
        proxy.retain_mini_evidence(tmp_path, "failed generation")
        client = http.client.HTTPConnection("127.0.0.1", int(url.rsplit(":", 1)[1]), timeout=3)
        client.request("POST", "/v1/chat/completions", json.dumps({"model": "fake", "messages": [], "stream": False}))
        response = client.getresponse()
        with pytest.raises(http.client.IncompleteRead):
            response.read()
        client.close()
        proxy.finish_mini_evidence()
        metrics = proxy.metrics.snapshot()
        assert metrics["model_responses"] == 0
        assert metrics["calls"] == 0
        assert "fake generation failed" in metrics["upstream_error"]


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _make_mini_runner_rig(tmp_path, models=("toy-model",)):
    tasks_dir = tmp_path / "tasks"
    task_dir = tasks_dir / "toy_pack" / "toy_task"
    task_dir.mkdir(parents=True)
    (tasks_dir / "toy_pack" / "pack.toml").write_text('id = "toy-pack"\nversion = "1"\n')
    (task_dir / "task.toml").write_text(
        'id = "toy"\nprompt = "prompt.md"\nartifacts = ["output.txt"]\n'
        "timeout_s = 10\nagent_timeout_s = 15\nseeds = []\n"
    )
    (task_dir / "prompt.md").write_text("Write output.txt containing READY.")
    (task_dir / "grade.py").write_text(
        "import json, sys\nfrom pathlib import Path\n"
        "p = Path(sys.argv[1]) / 'output.txt'\n"
        "ok = p.is_file() and p.read_text().strip() == 'READY'\n"
        "print(json.dumps({'status': 'pass' if ok else 'fail', 'failure_reason': '' if ok else 'no_artifact'}))\n"
    )
    models_toml = tmp_path / "models.toml"
    models_toml.write_text(
        "".join(
            f'["{name}"]\ntag = "{name}:latest"\nbackend = "local"\n'
            for name in models
        )
    )
    return models_toml, tasks_dir, tmp_path / "results.csv"


def _retrying_mini_script(tmp_path):
    script = tmp_path / "retrying_mini.py"
    script.write_text(
        "import http.client, json, sys, time, urllib.parse\n"
        "proxy = urllib.parse.urlsplit(sys.argv[1])\n"
        "body = json.dumps({'model': 'fake', 'messages': [], 'stream': False})\n"
        "for attempt in range(4):\n"
        "    if attempt > 0:\n"
        "        time.sleep(0.45)\n"
        "    conn = http.client.HTTPConnection(proxy.hostname, proxy.port, timeout=0.2 if attempt == 0 else 2)\n"
        "    try:\n"
        "        conn.request('POST', '/v1/chat/completions', body, {'Content-Type': 'application/json', 'x-stainless-retry-count': str(attempt)})\n"
        "        resp = conn.getresponse()\n"
        "        resp.read()\n"
        "    except (TimeoutError, OSError, http.client.HTTPException):\n"
        "        pass\n"
        "    finally:\n"
        "        conn.close()\n"
        "sys.exit(1)\n"
    )
    return script


def test_mini_failfast_after_cancel_opt_in_vs_default_off(tmp_path, monkeypatch):
    import report
    import resultslog
    import types

    models_toml, tasks_dir, results_path = _make_mini_runner_rig(tmp_path)
    retrying_script = _retrying_mini_script(tmp_path)
    adapter = types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: (
            [sys.executable, str(retrying_script), proxy_url],
            dict(os.environ),
        ),
        version=lambda: "fake-mini 1.0",
    )
    monkeypatch.setattr(runner, "get_adapter", lambda name: adapter)
    monkeypatch.setattr(runner, "_memory_preflight", lambda *a: None)
    monkeypatch.setattr(runner, "_runtime_settings", lambda *a: ({"temperature": 0.6}, {}, []))
    monkeypatch.setattr(runner, "PROXY_PORT", _free_port())

    with model_server(stall=True) as (proxy, _url, state):
        monkeypatch.setattr(runner, "PROXY_UPSTREAM", f"http://127.0.0.1:{proxy.upstream_port}")

        # This stand-in deliberately retries after the fence to exercise the opt-in.
        assert runner.run(
            ["toy-model"], ["mini-swe-agent"], "toy-pack",
            models_toml=models_toml, tasks_dir=tasks_dir, results_path=results_path,
        ) == 0
        assert state["cancelled"].wait(2)
        state["cancelled"].clear()

        # Opt-in on: ends promptly after the proxy fences the cancelled generation.
        assert runner.run(
            ["toy-model"], ["mini-swe-agent"], "toy-pack",
            models_toml=models_toml, tasks_dir=tasks_dir, results_path=results_path,
            mini_failfast_after_cancel=True,
        ) == 0
        assert state["cancelled"].wait(2)
        assert state["calls"] == 2

    rows = resultslog.read(results_path)
    assert len(rows) == 2
    default_row, failfast_row = rows

    # Default off keeps baseline condition, metadata, retries, and wall time.
    assert default_row["condition"] == "protocol=3;mini-retry-policy=single-attempt-v1;mini-request-timeout=120"
    assert json.loads(default_row["sampling_params"])["overrides"] == {}
    assert default_row["status"] == "error"
    default_events = records(Path(default_row["notes"]) / "mini_requests.jsonl")
    default_starts = [e for e in default_events if e["event"] == "request_start"]
    assert len(default_starts) == 4
    assert default_row["wall_time_s"] >= 1.2

    # Opt-in on ends promptly, records fenced_cancellation (not infra error), and marks condition.
    assert failfast_row["status"] == "fail"
    assert failfast_row["failure_reason"] == "fenced_cancellation"
    assert ";mini-failfast-after-cancel=1" in failfast_row["condition"]
    assert json.loads(failfast_row["sampling_params"])["overrides"] == {
        "mini_failfast_after_cancel": True
    }
    failfast_ws = Path(failfast_row["notes"])
    assert json.loads((failfast_ws / "mini_process.json").read_text())["outcome"] == "fenced_cancellation"
    failfast_events = records(failfast_ws / "mini_requests.jsonl")
    failfast_starts = [e for e in failfast_events if e["event"] == "request_start"]
    assert len(failfast_starts) == 1
    assert any(e["event"] == "cell_cancelled" for e in failfast_events)
    assert failfast_row["wall_time_s"] < 1.0

    # Baseline and fail-fast rows stay separable in report aggregation.
    aggregate = report._aggregate(rows)
    assert len(aggregate["cells"]) == 2
    assert aggregate["close_call"] is None


def test_mini_failfast_applies_to_every_arm_and_leaves_other_harnesses_unaffected(tmp_path, monkeypatch):
    import resultslog
    import types

    models_toml, tasks_dir, results_path = _make_mini_runner_rig(tmp_path, models=("arm-a", "arm-b"))
    retrying_script = _retrying_mini_script(tmp_path)
    pi_script = tmp_path / "fake_pi.py"
    pi_script.write_text(
        "import json\n"
        "open('output.txt', 'w').write('READY')\n"
        "print(json.dumps({'type': 'tool_execution_start'}))\n"
        "print(json.dumps({'type': 'agent_end'}))\n"
    )
    adapters = {
        "mini-swe-agent": types.SimpleNamespace(
            command=lambda prompt, entry, proxy_url: (
                [sys.executable, str(retrying_script), proxy_url],
                dict(os.environ),
            ),
            version=lambda: "fake-mini 1.0",
        ),
        "pi": types.SimpleNamespace(
            command=lambda prompt, entry, proxy_url: (
                [sys.executable, str(pi_script)],
                dict(os.environ),
            ),
            version=lambda: "fake-pi 1.0",
        ),
    }
    monkeypatch.setattr(runner, "get_adapter", lambda name: adapters[name])
    monkeypatch.setattr(runner, "_memory_preflight", lambda *a: None)
    monkeypatch.setattr(runner, "_runtime_settings", lambda *a: ({"temperature": 0.6}, {}, []))
    monkeypatch.setattr(runner, "PROXY_PORT", _free_port())

    with model_server(stall=True) as (proxy, _url, state):
        monkeypatch.setattr(runner, "PROXY_UPSTREAM", f"http://127.0.0.1:{proxy.upstream_port}")
        assert runner.run(
            ["arm-a", "arm-b"], ["mini-swe-agent", "pi"], "toy-pack",
            models_toml=models_toml, tasks_dir=tasks_dir, results_path=results_path,
            mini_failfast_after_cancel=True,
        ) == 0

    rows = resultslog.read(results_path)
    assert len(rows) == 4
    mini_rows = [r for r in rows if r["harness"] == "mini-swe-agent"]
    pi_rows = [r for r in rows if r["harness"] == "pi"]
    assert len(mini_rows) == 2
    assert len(pi_rows) == 2
    for row in mini_rows:
        assert (row["status"], row["failure_reason"]) == ("fail", "fenced_cancellation")
        assert ";mini-failfast-after-cancel=1" in row["condition"]
        assert json.loads(row["sampling_params"])["overrides"] == {
            "mini_failfast_after_cancel": True
        }
        assert row["wall_time_s"] < 1.0
    for row in pi_rows:
        assert (row["status"], row["failure_reason"]) == ("pass", None)
        assert "mini-failfast-after-cancel" not in row["condition"]
        assert json.loads(row["sampling_params"])["overrides"] == {}
