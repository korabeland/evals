"""Tests for runner.py — no live model, no real harness binary.

Fake harness adapters return [sys.executable, script] where the script does
whatever the scenario needs (write the artifact, write nothing, sleep past
the timeout). The proxy is stubbed with fixed metric sums so rows have
deterministic token/timing fields without any network traffic. Grading runs
for real against a toy on-disk task — the pass/fail rows come from the real
grade.py contract, not a mocked verdict.

Also covers pi.ensure_provider_entry against tmp models.json files (never
the real ~/.pi path).
"""

import _thread
import json
import os
import shutil
import sys
import textwrap
import threading
import time
import types
import uuid
from pathlib import Path

import pytest

import config
import ollamaapi
import resultslog
import runner
import workspace
from harnesses import pi

# ---------------------------------------------------------------------------
# Fixtures / builders
# ---------------------------------------------------------------------------

GRADE_PY = textwrap.dedent(
    """\
    import json, sys
    from pathlib import Path

    ws = Path(sys.argv[1])
    art = ws / "output.txt"
    if not art.is_file():
        print(json.dumps({"status": "fail", "failure_reason": "no_artifact"}))
    elif art.read_text().strip() == "READY":
        print(json.dumps({"status": "pass", "failure_reason": ""}))
    else:
        print(json.dumps({"status": "fail", "failure_reason": "wrong_answer"}))
    """
)


def make_pack(tmp_path):
    """A toy pack with one task graded by artifact content (READY)."""
    tasks_dir = tmp_path / "tasks"
    task_dir = tasks_dir / "toy_pack" / "toy_task"
    task_dir.mkdir(parents=True)
    (tasks_dir / "toy_pack" / "pack.toml").write_text(
        'id = "toy-pack"\nversion = "1"\n'
    )
    (task_dir / "task.toml").write_text(
        'id = "toy"\nprompt = "prompt.md"\nartifacts = ["output.txt"]\n'
        "timeout_s = 30\nseeds = []\n"
    )
    (task_dir / "prompt.md").write_text("Create output.txt containing exactly READY.")
    (task_dir / "grade.py").write_text(GRADE_PY)
    return tasks_dir


def make_models_toml(tmp_path):
    p = tmp_path / "models.toml"
    p.write_text(
        '["toy-model"]\n'
        'tag = "toy-model:latest"\n'
        'backend = "local"\n'
        "context_length = 8192\n"
        "temperature = 0.2\n"
    )
    return p


def write_script(tmp_path, name, body):
    script = tmp_path / name
    script.write_text(body)
    return script


def fake_adapter(script_path):
    """A fake harness module: runs the given python script in the workspace."""
    return types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: (
            [sys.executable, str(script_path)],
            dict(os.environ),
        ),
        version=lambda: "fake 1.0",
    )


class StubMetrics:
    """Fixed sums: 2 calls, 100 prompt + 50 completion tokens over 10s wall,
    1.0s of summed TTFB — so prefill = 100.0 tok/s and decode = 50/9 tok/s."""

    def __init__(self):
        self.reset_calls = 0

    def reset(self):
        self.reset_calls += 1

    def snapshot(self):
        return {
            "calls": 2,
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "wall_time_s": 10.0,
            "first_token_latencies": [0.4, 0.6],
            "errored_calls": 0,
        }


class StubProxy:
    """Same constructor/start/stop surface as LoggingProxy, zero networking."""

    instances = []

    def __init__(self, upstream_base_url, port, extra_headers=None):
        self.metrics = StubMetrics()
        self.applied_max_tokens = set()
        self.sent_temperatures = []
        self.port = port
        self.started = False
        self.stopped = False
        self.cancelled = 0
        self.instances.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def cancel_in_flight(self):
        self.cancelled += 1


@pytest.fixture
def rig(tmp_path, monkeypatch):
    """Common runner test rig: toy pack + registry, stubbed proxy, dead
    upstream (so digest/memory side-channels fail fast and blank), tracked
    workspaces, and an injectable fake-adapter registry."""
    adapters = {}
    StubProxy.instances.clear()
    monkeypatch.setattr(runner, "get_adapter", lambda name: adapters[name])
    monkeypatch.setattr(runner, "LoggingProxy", StubProxy)
    # Preflight validation reads config.HARNESSES; the fake harness names
    # only exist in the rig's adapter registry, so that registry doubles as
    # the valid-names set for the duration of a test.
    monkeypatch.setattr(config, "HARNESSES", adapters)
    # Nothing listens on port 9 — connection refused instantly, so the
    # digest fetch and memory poller exercise their tolerate-unreachable
    # paths without slowing the tests down.
    monkeypatch.setattr(runner, "PROXY_UPSTREAM", "http://127.0.0.1:9")
    real_post = ollamaapi.post_json
    monkeypatch.setattr(
        ollamaapi,
        "post_json",
        lambda url, *args, **kwargs: (
            {"details": {"format": "gguf"}}
            if url == "http://127.0.0.1:9/api/show"
            else real_post(url, *args, **kwargs)
        ),
    )
    # Belt and suspenders: even if a fake adapter grew the pi prepare hook,
    # the suite must never touch the real ~/.pi during tests.
    monkeypatch.setattr(pi, "MODELS_JSON", tmp_path / "guard-models.json")
    monkeypatch.setattr(pi, "_ensured", set())

    created = []
    real_create = workspace.create

    def tracking_create(task):
        ws = real_create(task)
        created.append(ws)
        return ws

    monkeypatch.setattr(workspace, "create", tracking_create)

    rig = types.SimpleNamespace(
        tmp_path=tmp_path,
        adapters=adapters,
        created=created,
        tasks_dir=make_pack(tmp_path),
        models_toml=make_models_toml(tmp_path),
        results_path=tmp_path / "results.csv",
    )
    yield rig
    for ws in created:  # tidy up any kept-on-fail workspaces
        shutil.rmtree(ws, ignore_errors=True)


def run_rig(rig, harnesses, reps=1, task=None, keep_passing_workspaces=False):
    return runner.run(
        models=["toy-model"],
        harnesses=harnesses,
        pack="toy-pack",
        task=task,
        reps=reps,
        models_toml=rig.models_toml,
        tasks_dir=rig.tasks_dir,
        results_path=rig.results_path,
        keep_passing_workspaces=keep_passing_workspaces,
    )


@pytest.mark.skipif(
    not Path("/usr/bin/sandbox-exec").is_file(), reason="requires macOS sandbox-exec"
)
def test_sandbox_denials_are_kept_in_result_notes(rig, real_sandbox_launcher):
    fake_home = Path(__file__).resolve().parent / f".sandbox-home-{uuid.uuid4().hex}"
    desktop = fake_home / "Desktop"
    desktop.mkdir(parents=True)
    try:
        script = write_script(
            rig.tmp_path,
            "sandbox_attempt.py",
            f"from pathlib import Path\n"
            f"Path('output.txt').write_text('READY')\n"
            f"try:\n"
            f"    Path({str(desktop / 'outside.txt')!r}).write_text('blocked')\n"
            f"except OSError as exc:\n"
            f"    print(exc, file=__import__('sys').stderr)\n",
        )
        env = dict(os.environ)
        env["HOME"] = str(fake_home)
        rig.adapters["pi"] = types.SimpleNamespace(
            command=lambda prompt, entry, proxy_url: (
                [sys.executable, str(script)],
                env,
            ),
            version=lambda: "fake 1.0",
        )

        assert run_rig(rig, ["pi"]) == 0
        row = resultslog.read(rig.results_path)[0]
        assert row["status"] == "pass"
        assert "sandbox denied write:" in row["notes"]
        assert "Operation not permitted" in row["notes"]
        assert not (desktop / "outside.txt").exists()
    finally:
        shutil.rmtree(fake_home, ignore_errors=True)


def test_node_style_sandbox_denial_is_kept_in_result_notes(rig):
    script = write_script(
        rig.tmp_path,
        "node_sandbox_attempt.py",
        "from pathlib import Path\n"
        "Path('output.txt').write_text('READY')\n"
        "print('EPERM: operation not permitted')\n",
    )
    rig.adapters["pi"] = types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: (
            [sys.executable, str(script)],
            dict(os.environ),
        ),
        version=lambda: "fake 1.0",
    )

    assert run_rig(rig, ["pi"]) == 0
    row = resultslog.read(rig.results_path)[0]
    assert row["status"] == "pass"
    assert "sandbox denied write:" in row["notes"]
    assert "EPERM: Operation not permitted" in row["notes"]


def test_run_temp_environment_is_inside_workspace(rig):
    script = write_script(
        rig.tmp_path,
        "run_temp_environment.py",
        "import os, tempfile\n"
        "from pathlib import Path\n"
        "root = Path.cwd().resolve()\n"
        "tmp = Path(os.environ['TMPDIR']).resolve()\n"
        "assert Path(os.environ['TEMP']).resolve() == tmp\n"
        "assert Path(os.environ['TMP']).resolve() == tmp\n"
        "assert tmp.is_relative_to(root)\n"
        "assert Path(tempfile.gettempdir()).resolve() == tmp\n"
        "with tempfile.NamedTemporaryFile() as f:\n"
        "    assert Path(f.name).parent.resolve() == tmp\n"
        "Path('output.txt').write_text('READY')\n",
    )
    rig.adapters["pi"] = types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: (
            [sys.executable, str(script)],
            dict(os.environ),
        ),
        version=lambda: "fake 1.0",
    )

    assert run_rig(rig, ["pi"]) == 0
    row = resultslog.read(rig.results_path)[0]
    assert row["status"] == "pass"


def test_pi_json_line_sandbox_denial_note_keeps_only_kind_and_path(rig):
    script = write_script(
        rig.tmp_path,
        "pi_json_sandbox_attempt.py",
        "import json\n"
        "from pathlib import Path\n"
        "Path('output.txt').write_text('READY')\n"
        "denial = \"PermissionError: [Errno 1] Operation not permitted: '/tmp/test_ledger.json'\"\n"
        "print(json.dumps({'type': 'message', 'text': denial + '\\n' + ('x' * 20000)}))\n",
    )
    rig.adapters["pi"] = types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: (
            [sys.executable, str(script)],
            dict(os.environ),
        ),
        version=lambda: "fake 1.0",
    )

    assert run_rig(rig, ["pi"]) == 0
    note = resultslog.read(rig.results_path)[0]["notes"]
    assert note == (
        "sandbox denied write: PermissionError: [Errno 1] Operation not permitted: "
        "'/tmp/test_ledger.json'"
    )


@pytest.mark.parametrize(
    "message,expected",
    [
        ("EPERM: operation not permitted, open '/tmp/x'", "EPERM: Operation not permitted: '/tmp/x'"),
        ("touch: /tmp/x: Operation not permitted", "Operation not permitted: '/tmp/x'"),
        ("/bin/bash: line 1: /tmp/x: Operation not permitted", "Operation not permitted: '/tmp/x'"),
        ("touch: ../x: Operation not permitted", "Operation not permitted: '../x'"),
        ("touch: scratch/out.txt: Operation not permitted", "Operation not permitted: 'scratch/out.txt'"),
        ("touch: link: Operation not permitted", "Operation not permitted: 'link'"),
        ('touch: "scratch dir/it\'s.txt": Operation not permitted', "Operation not permitted: 'scratch dir/it's.txt'"),
    ],
)
def test_sandbox_denial_notes_extract_paths_around_error_phrase(rig, message, expected):
    script = write_script(
        rig.tmp_path,
        "path_position_sandbox_attempt.py",
        "import json\n"
        "from pathlib import Path\n"
        "Path('output.txt').write_text('READY')\n"
        f"print(json.dumps({{'text': {message!r}}}))\n",
    )
    rig.adapters["pi"] = types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: (
            [sys.executable, str(script)], dict(os.environ)
        ),
        version=lambda: "fake 1.0",
    )

    assert run_rig(rig, ["pi"]) == 0
    assert resultslog.read(rig.results_path)[0]["notes"] == f"sandbox denied write: {expected}"


def test_pi_long_json_line_keeps_early_sandbox_denial(rig):
    script = write_script(
        rig.tmp_path,
        "long_json_sandbox_attempt.py",
        "import json\n"
        "from pathlib import Path\n"
        "Path('output.txt').write_text('READY')\n"
        "print(json.dumps({'text': \"EPERM: operation not permitted, open '/tmp/early.tmp'\" + 'x' * 70000}))\n",
    )
    rig.adapters["pi"] = types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: (
            [sys.executable, str(script)], dict(os.environ)
        ),
        version=lambda: "fake 1.0",
    )

    assert run_rig(rig, ["pi"]) == 0
    assert resultslog.read(rig.results_path)[0]["notes"] == (
        "sandbox denied write: EPERM: Operation not permitted: '/tmp/early.tmp'"
    )


def test_truncated_json_denial_decodes_escaped_path_quotes(rig):
    script = write_script(
        rig.tmp_path,
        "truncated_json_sandbox_attempt.py",
        "from pathlib import Path\n"
        "Path('output.txt').write_text('READY')\n"
        "import sys\n"
        "sys.stdout.write(r'{\"text\":\"EPERM: operation not permitted: \\\"/tmp/x\\\"')\n",
    )
    rig.adapters["pi"] = types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: (
            [sys.executable, str(script)], dict(os.environ)
        ),
        version=lambda: "fake 1.0",
    )

    assert run_rig(rig, ["pi"]) == 0
    assert resultslog.read(rig.results_path)[0]["notes"] == (
        "sandbox denied write: EPERM: Operation not permitted: '/tmp/x'"
    )


def test_truncated_pi_json_finds_denial_in_later_field(rig):
    script = write_script(
        rig.tmp_path,
        "truncated_pi_json_sandbox_attempt.py",
        "from pathlib import Path\n"
        "Path('output.txt').write_text('READY')\n"
        "import sys\n"
        "sys.stdout.write(r'{\"type\":\"tool_execution_end\",\"result\":\"touch: /tmp/x: Operation not permitted')\n",
    )
    rig.adapters["pi"] = types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: (
            [sys.executable, str(script)], dict(os.environ)
        ),
        version=lambda: "fake 1.0",
    )

    assert run_rig(rig, ["pi"]) == 0
    assert resultslog.read(rig.results_path)[0]["notes"] == (
        "sandbox denied write: Operation not permitted: '/tmp/x'"
    )


def test_wall_time_excludes_full_transcript_denial_scan(rig, monkeypatch):
    script = write_script(
        rig.tmp_path,
        "timed_sandbox_attempt.py",
        "from pathlib import Path\n"
        "Path('output.txt').write_text('READY')\n"
        "print('EPERM: operation not permitted')\n",
    )
    rig.adapters["pi"] = types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: (
            [sys.executable, str(script)], dict(os.environ)
        ),
        version=lambda: "fake 1.0",
    )
    extract = runner._extract_sandbox_denials

    def delayed_extract(text):
        time.sleep(0.6)
        return extract(text)

    monkeypatch.setattr(runner, "_extract_sandbox_denials", delayed_extract)

    assert run_rig(rig, ["pi"]) == 0
    row = resultslog.read(rig.results_path)[0]
    assert row["status"] == "pass"
    assert row["wall_time_s"] < 0.5


def test_plain_sandbox_denial_preserves_literal_backslashes(rig):
    script = write_script(
        rig.tmp_path,
        "plain_backslash_sandbox_attempt.py",
        "from pathlib import Path\n"
        "Path('output.txt').write_text('READY')\n"
        "print(r'touch: scratch\\name: Operation not permitted')\n",
    )
    rig.adapters["pi"] = types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: (
            [sys.executable, str(script)], dict(os.environ)
        ),
        version=lambda: "fake 1.0",
    )

    assert run_rig(rig, ["pi"]) == 0
    assert resultslog.read(rig.results_path)[0]["notes"] == (
        "sandbox denied write: Operation not permitted: 'scratch\\name'"
    )


def test_long_sandbox_denial_keeps_error_head_in_result_notes(rig):
    long_path = "/private/tmp/" + "deep-directory/" * 80 + "Desktop/outside.txt"
    denial = f"[Errno 1] Operation not permitted: '{long_path}'"
    script = write_script(
        rig.tmp_path,
        "long_sandbox_attempt.py",
        "from pathlib import Path\n"
        "Path('output.txt').write_text('READY')\n"
        f"print({denial!r}, file=__import__('sys').stderr)\n",
    )
    rig.adapters["pi"] = types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: (
            [sys.executable, str(script)],
            dict(os.environ),
        ),
        version=lambda: "fake 1.0",
    )

    assert run_rig(rig, ["pi"]) == 0
    row = resultslog.read(rig.results_path)[0]
    note = row["notes"]
    assert note.startswith("sandbox denied write: [Errno 1] Operation not permitted")
    assert "..." in note
    assert "Desktop/outside.txt" in note
    assert len(note) <= len("sandbox denied write: ") + 240


def test_repeated_sandbox_denials_keep_error_heads_and_count_omissions(rig):
    script = write_script(
        rig.tmp_path,
        "repeated_sandbox_attempt.py",
        "from pathlib import Path\n"
        "Path('output.txt').write_text('READY')\n"
        "for _ in range(9):\n"
        "    print('EPERM: operation not permitted')\n",
    )
    rig.adapters["pi"] = types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: (
            [sys.executable, str(script)],
            dict(os.environ),
        ),
        version=lambda: "fake 1.0",
    )

    assert run_rig(rig, ["pi"]) == 0
    note = resultslog.read(rig.results_path)[0]["notes"]
    assert "EPERM: Operation not permitted" in note
    assert "more denials" in note
    assert len(note) <= len("sandbox denied write: ") + 240


@pytest.mark.parametrize(
    "record_prefix",
    [
        "EPERM: operation not permitted: ",
        '{"error":"Straße EPERM: operation not permitted: ',
    ],
    ids=["plain", "json"],
)
def test_long_non_python_sandbox_denials_preserve_error_head(rig, record_prefix):
    long_path = "deep-directory/" * 80 + "Desktop/outside.txt"
    record = record_prefix + long_path
    if record_prefix.startswith("{"):
        record += '"}'
    script = write_script(
        rig.tmp_path,
        "long_non_python_sandbox_attempt.py",
        "from pathlib import Path\n"
        "Path('output.txt').write_text('READY')\n"
        f"print({record!r})\n",
    )
    rig.adapters["pi"] = types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: (
            [sys.executable, str(script)],
            dict(os.environ),
        ),
        version=lambda: "fake 1.0",
    )

    assert run_rig(rig, ["pi"]) == 0
    note = resultslog.read(rig.results_path)[0]["notes"]
    assert "EPERM: Operation not permitted" in note
    assert "Desktop/outside.txt" in note
    assert len(note) <= len("sandbox denied write: ") + 240


def test_submitted_harness_that_stays_alive_remains_timeout(rig, monkeypatch):
    manifest = rig.tasks_dir / "toy_pack" / "toy_task" / "task.toml"
    manifest.write_text(manifest.read_text() + "agent_timeout_s = 2\n")
    script = write_script(
        rig.tmp_path,
        "submitted_sleep.py",
        """
import json, time
from pathlib import Path
Path('output.txt').write_text('READY')
Path('mini_lifecycle.jsonl').write_text(json.dumps({'event':'submitted','time':time.time()})+'\\n')
print('Submitted', flush=True)
time.sleep(60)
""",
    )
    rig.adapters["mini-swe-agent"] = fake_adapter(script)

    def retain(self, ws, prompt):
        (ws / "mini_prompt.txt").write_text(prompt)

    monkeypatch.setattr(StubProxy, "retain_mini_evidence", retain, raising=False)
    monkeypatch.setattr(
        StubProxy, "finish_mini_evidence", lambda self: None, raising=False
    )
    assert run_rig(rig, ["mini-swe-agent"]) == 0
    row = resultslog.read(rig.results_path)[0]
    assert row["status"] == "fail" and row["failure_reason"] == "timeout"
    ws = rig.created[0]
    assert not (ws / "grader_stdout.txt").exists()
    timing = json.loads((ws / "mini_process.json").read_text())
    assert timing["submitted"] is not None
    assert timing["submission_to_exit_s"] > 1


def _timeout_rig(rig, *, late_grading, write_page):
    pack_toml = rig.tasks_dir / "toy_pack" / "pack.toml"
    if late_grading:
        pack_toml.write_text(pack_toml.read_text() + "grade_late_timeouts = true\n")
    manifest = rig.tasks_dir / "toy_pack" / "toy_task" / "task.toml"
    manifest.write_text(manifest.read_text() + "agent_timeout_s = 2\n")
    script = write_script(
        rig.tmp_path,
        "late_writer.py",
        "import time\nfrom pathlib import Path\n"
        + ("Path('output.txt').write_text('READY')\n" if write_page else "")
        + "time.sleep(60)\n",
    )
    rig.adapters["pi"] = fake_adapter(script)
    assert run_rig(rig, ["pi"]) == 0
    return resultslog.read(rig.results_path)[0]


def test_late_grading_pack_grades_files_on_disk_after_the_time_limit(rig):
    row = _timeout_rig(rig, late_grading=True, write_page=True)
    assert row["status"] == "pass" and not row["failure_reason"]
    assert ";finished_late=1" in row["condition"]


def test_late_grading_keeps_infrastructure_error_duration_and_marker(rig, monkeypatch):
    monkeypatch.setattr(
        runner.grading,
        "grade",
        lambda *_args: runner.grading.Verdict("error", "browser_grader_crash", 3.25),
    )
    row = _timeout_rig(rig, late_grading=True, write_page=True)
    assert (row["status"], row["failure_reason"]) == ("error", "browser_grader_crash")
    assert ";finished_late=1" in row["condition"]
    assert json.loads(row["sampling_params"])["grade_duration_s"] == 3.25


def test_late_grading_pack_keeps_a_plain_timeout_when_no_page_was_written(rig):
    row = _timeout_rig(rig, late_grading=True, write_page=False)
    assert row["status"] == "fail" and row["failure_reason"] == "timeout"
    assert "finished_late" not in row["condition"]


def test_pack_without_late_grading_still_fails_a_timeout_ungraded(rig):
    row = _timeout_rig(rig, late_grading=False, write_page=True)
    assert row["status"] == "fail" and row["failure_reason"] == "timeout"
    assert "finished_late" not in row["condition"]


def assert_process_gone(pid, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    pytest.fail(f"process {pid} is still alive after the harness kill")


# ---------------------------------------------------------------------------
# Scenario (a): pass row
# ---------------------------------------------------------------------------


def test_pass_row(rig):
    script = write_script(
        rig.tmp_path,
        "pass_script.py",
        'open("output.txt", "w").write("READY")\n',
    )
    rig.adapters["fake-pass"] = fake_adapter(script)

    assert run_rig(rig, ["fake-pass"]) == 0

    rows = resultslog.read(rig.results_path)
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "pass"
    assert row["failure_reason"] is None
    assert row["repetition_index"] == 0
    assert row["harness"] == "fake-pass"
    assert row["harness_version"] == "fake 1.0"
    assert row["model_tag"] == "toy-model:latest"
    assert row["backend_type"] == "local"
    assert row["backend_name"] == "local"
    assert row["task_pack"] == "toy-pack"
    assert row["task_pack_version"] == "1"
    assert row["task"] == "toy"
    assert row["context_length"] is None
    assert row["temperature"] is None
    assert row["run_id"] is not None
    assert row["timestamp"] is not None
    # Metrics from the stubbed accumulator.
    assert row["prompt_tokens"] == 100
    assert row["completion_tokens"] == 50
    assert row["total_tokens"] == 150
    assert row["wall_time_s"] > 0
    assert row["prefill_tokens_per_sec"] == 100.0
    assert row["decode_tokens_per_sec"] == pytest.approx(50 / 9.0, abs=0.01)
    # Dead upstream -> blank digest and memory, not a crash.
    assert row["model_digest"] is None
    assert row["peak_memory_mb"] is None
    # Passing workspace is deleted, so notes stays blank.
    assert row["notes"] is None
    assert len(rig.created) == 1
    assert not rig.created[0].exists()


def test_opt_in_keeps_passing_workspace_and_records_path(rig):
    script = write_script(
        rig.tmp_path,
        "kept_pass_script.py",
        'open("output.txt", "w").write("READY")\n',
    )
    rig.adapters["fake-pass"] = fake_adapter(script)

    assert run_rig(rig, ["fake-pass"], keep_passing_workspaces=True) == 0

    row = resultslog.read(rig.results_path)[0]
    kept = Path(row["notes"])
    assert kept == rig.created[0]
    assert kept.is_dir()
    assert (kept / "output.txt").read_text() == "READY"


# ---------------------------------------------------------------------------
# Scenario (b): repetitions
# ---------------------------------------------------------------------------


def test_reps_three_rows_three_workspaces(rig):
    script = write_script(
        rig.tmp_path,
        "pass_script.py",
        'open("output.txt", "w").write("READY")\n',
    )
    rig.adapters["fake-pass"] = fake_adapter(script)

    assert run_rig(rig, ["fake-pass"], reps=3) == 0

    rows = resultslog.read(rig.results_path)
    assert [r["repetition_index"] for r in rows] == [0, 1, 2]
    assert all(r["status"] == "pass" for r in rows)
    assert len(rig.created) == 3
    assert len(set(rig.created)) == 3  # three distinct workspaces
    # All three rows belong to one invocation.
    assert len({r["run_id"] for r in rows}) == 1


# ---------------------------------------------------------------------------
# Scenario (c): one adapter raises, the sweep continues
# ---------------------------------------------------------------------------


def test_adapter_exception_becomes_error_row_and_sweep_continues(rig):
    def boom(prompt, entry, proxy_url):
        raise RuntimeError("boom: adapter exploded")

    rig.adapters["fake-boom"] = types.SimpleNamespace(
        command=boom, version=lambda: "boom 0.1"
    )
    script = write_script(
        rig.tmp_path,
        "pass_script.py",
        'open("output.txt", "w").write("READY")\n',
    )
    rig.adapters["fake-pass"] = fake_adapter(script)

    assert run_rig(rig, ["fake-boom", "fake-pass"]) == 0

    rows = resultslog.read(rig.results_path)
    assert len(rows) == 2
    assert rows[0]["harness"] == "fake-boom"
    assert rows[0]["status"] == "error"
    assert "boom: adapter exploded" in rows[0]["failure_reason"]
    assert rows[1]["harness"] == "fake-pass"
    assert rows[1]["status"] == "pass"


# ---------------------------------------------------------------------------
# Scenario (d): fail keeps the workspace, path in notes
# ---------------------------------------------------------------------------


def test_fail_keeps_workspace_with_path_in_notes(rig):
    script = write_script(rig.tmp_path, "fail_script.py", "pass\n")  # no artifact
    rig.adapters["fake-fail"] = fake_adapter(script)

    assert run_rig(rig, ["fake-fail"]) == 0

    rows = resultslog.read(rig.results_path)
    row = rows[0]
    assert row["status"] == "fail"
    assert row["failure_reason"] == "no_artifact"
    kept = row["notes"]
    assert kept is not None
    kept_path = rig.created[0]
    assert str(kept_path) == kept
    assert kept_path.is_dir()
    assert (kept_path / "harness_stdout.txt").exists()
    assert (kept_path / "harness_stderr.txt").exists()


# ---------------------------------------------------------------------------
# Scenario (e): harness timeout — fail/timeout, group killed, sweep continues
# ---------------------------------------------------------------------------


def test_harness_timeout_is_model_failure_and_kills_process_group(rig, monkeypatch):
    task_manifest = rig.tasks_dir / "toy_pack" / "toy_task" / "task.toml"
    task_manifest.write_text(task_manifest.read_text() + "agent_timeout_s = 2\n")
    sleep_script = write_script(
        rig.tmp_path,
        "sleep_script.py",
        textwrap.dedent(
            """\
            import os, subprocess, sys, time
            open("pid.txt", "w").write(str(os.getpid()))
            child = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(60)"])
            open("child_pid.txt", "w").write(str(child.pid))
            time.sleep(60)
            """
        ),
    )
    pass_script = write_script(
        rig.tmp_path,
        "pass_script.py",
        'open("output.txt", "w").write("READY")\n',
    )
    rig.adapters["fake-sleep"] = fake_adapter(sleep_script)
    rig.adapters["fake-pass"] = fake_adapter(pass_script)

    assert run_rig(rig, ["fake-sleep", "fake-pass"]) == 0

    rows = resultslog.read(rig.results_path)
    assert len(rows) == 2

    timeout_row = rows[0]
    # Binding review fix: a hang is a MODEL failure counted against pass
    # rate, never status=error.
    assert timeout_row["status"] == "fail"
    assert timeout_row["failure_reason"] == "timeout"
    kept = rig.created[0]
    assert str(kept) == timeout_row["notes"]

    # The whole process group died: neither the harness script nor the
    # child it spawned survives the kill.
    harness_pid = int((kept / "pid.txt").read_text())
    child_pid = int((kept / "child_pid.txt").read_text())
    assert_process_gone(harness_pid)
    assert_process_gone(child_pid)

    # The sweep continued past the hang.
    assert rows[1]["harness"] == "fake-pass"
    assert rows[1]["status"] == "pass"
    assert sum(proxy.cancelled for proxy in StubProxy.instances) == 1


# ---------------------------------------------------------------------------
# Scenario (e2): Ctrl-C mid-harness — the 2am scenario. start_new_session
# means terminal SIGINT never reaches the harness, so the runner must kill
# the process group itself and re-raise so the sweep stops.
# ---------------------------------------------------------------------------


def test_keyboard_interrupt_kills_harness_group_and_propagates(rig):
    sleep_script = write_script(
        rig.tmp_path,
        "sleep_script.py",
        textwrap.dedent(
            """\
            import os, subprocess, sys, time
            open("pid.txt", "w").write(str(os.getpid()))
            child = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(60)"])
            open("child_pid.txt", "w").write(str(child.pid))
            time.sleep(60)
            """
        ),
    )
    rig.adapters["fake-sleep"] = fake_adapter(sleep_script)

    def interrupt_once_harness_is_running():
        # Wait for the harness script's child to exist — by then the main
        # thread is parked in proc.wait() inside _run_harness — then raise
        # KeyboardInterrupt in the main thread, like a terminal Ctrl-C.
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if rig.created and (rig.created[0] / "child_pid.txt").exists():
                time.sleep(0.1)  # let the main thread settle into wait()
                _thread.interrupt_main()
                return
            time.sleep(0.02)

    trigger = threading.Thread(target=interrupt_once_harness_is_running, daemon=True)
    trigger.start()

    # The interrupt must propagate out of run() — a sweep the operator
    # killed must actually stop, not swallow the signal as an error row.
    with pytest.raises(KeyboardInterrupt):
        run_rig(rig, ["fake-sleep"])
    trigger.join(timeout=5)

    # And the harness process group must be dead: neither the script nor
    # the child it spawned survives the interrupt.
    kept = rig.created[0]
    assert_process_gone(int((kept / "pid.txt").read_text()))
    assert_process_gone(int((kept / "child_pid.txt").read_text()))


def test_keyboard_interrupt_trims_retained_transcript(rig, monkeypatch):
    rig.adapters["fake-interrupt"] = fake_adapter("unused")

    def interrupt_after_writing(
        argv, env, ws, timeout_s, model_failure_exit_codes=(), on_process_exit=None
    ):
        (ws / "harness_stdout.txt").write_text(
            '{"type":"agent_start"}\n'
            '{"type":"message_update","message":{"content":"partial"}}\n'
            '{"type":"message_end","message":{"content":"final"}}\n'
        )
        raise KeyboardInterrupt

    monkeypatch.setattr(runner, "_run_harness", interrupt_after_writing)

    with pytest.raises(KeyboardInterrupt):
        run_rig(rig, ["fake-interrupt"])

    transcript = (rig.created[0] / "harness_stdout.txt").read_text().splitlines()
    assert [json.loads(line)["type"] for line in transcript] == [
        "agent_start",
        "message_end",
    ]
    assert (rig.created[0] / "harness_stdout_tail.txt").exists()


def test_post_harness_error_trims_retained_transcript(rig, monkeypatch):
    rig.adapters["fake-error"] = fake_adapter("unused")

    def finish_harness(
        argv, env, ws, timeout_s, model_failure_exit_codes=(), on_process_exit=None
    ):
        (ws / "harness_stdout.txt").write_text(
            '{"type":"agent_start"}\n'
            '{"type":"message_update","message":{"content":"partial"}}\n'
            '{"type":"message_end","message":{"content":"final"}}\n'
        )
        return "ok", ""

    def fail_grading(*args):
        raise RuntimeError("grader decode failed")

    monkeypatch.setattr(runner, "_run_harness", finish_harness)
    monkeypatch.setattr(runner.grading, "grade", fail_grading)

    assert run_rig(rig, ["fake-error"]) == 0

    row = resultslog.read(rig.results_path)[0]
    assert row["status"] == "error"
    assert row["failure_reason"] == "grader decode failed"
    transcript = (rig.created[0] / "harness_stdout.txt").read_text().splitlines()
    assert [json.loads(line)["type"] for line in transcript] == [
        "agent_start",
        "message_end",
    ]
    assert (rig.created[0] / "harness_stdout_tail.txt").exists()


# ---------------------------------------------------------------------------
# Scenario (f): missing binary — infra error naming the path
# ---------------------------------------------------------------------------


def test_missing_binary_is_error_row_naming_the_path(rig):
    missing = "/nonexistent/eval-binary-xyz"
    rig.adapters["fake-missing"] = types.SimpleNamespace(
        command=lambda prompt, entry, proxy_url: ([missing], dict(os.environ)),
        version=lambda: "",
    )

    assert run_rig(rig, ["fake-missing"]) == 0

    rows = resultslog.read(rig.results_path)
    row = rows[0]
    assert row["status"] == "error"
    assert missing in row["failure_reason"]
    # Infra errors keep the workspace too — the captured stderr is the clue.
    assert row["notes"] is not None


# ---------------------------------------------------------------------------
# Scenario (g): pi.ensure_provider_entry against tmp models.json files
# ---------------------------------------------------------------------------

PROXY_URL = "http://127.0.0.1:18435"


def test_ensure_provider_entry_is_additive_and_idempotent(tmp_path):
    mj = tmp_path / "models.json"
    original_ollama = {
        "baseUrl": "http://localhost:11434/v1",
        "api": "openai-completions",
        "apiKey": "ollama",
        "compat": {"supportsDeveloperRole": False},
        "models": [{"id": "qwen3:8b"}, {"id": "llama3:8b"}],
    }
    mj.write_text(json.dumps({"providers": {"ollama": original_ollama}}, indent=2))

    pi.ensure_provider_entry(mj, PROXY_URL, "toy-model:latest")

    data = json.loads(mj.read_text())
    # The user's provider is untouched, dict-equal to what was there before.
    assert data["providers"]["ollama"] == original_ollama
    entry = data["providers"]["eval-proxy"]
    assert entry["baseUrl"] == "http://127.0.0.1:18435/v1"
    assert entry["api"] == "openai-completions"
    assert entry["apiKey"] == "ollama"
    assert entry["compat"] == {
        "supportsDeveloperRole": False,
        "supportsReasoningEffort": False,
    }
    assert entry["models"] == [{"id": "toy-model:latest"}]

    # Idempotent: same call, byte-identical file.
    before = mj.read_text()
    pi.ensure_provider_entry(mj, PROXY_URL, "toy-model:latest")
    assert mj.read_text() == before

    # A second tag appends and keeps the first.
    pi.ensure_provider_entry(mj, PROXY_URL, "other-model:8b")
    ids = [
        m["id"] for m in json.loads(mj.read_text())["providers"]["eval-proxy"]["models"]
    ]
    assert ids == ["toy-model:latest", "other-model:8b"]


def test_ensure_provider_entry_creates_missing_file(tmp_path):
    mj = tmp_path / "agent" / "models.json"  # parent dir doesn't exist yet
    pi.ensure_provider_entry(mj, PROXY_URL, "toy-model:latest")
    data = json.loads(mj.read_text())
    assert set(data["providers"]) == {"eval-proxy"}
    assert data["providers"]["eval-proxy"]["models"] == [{"id": "toy-model:latest"}]


def test_ensure_provider_entry_sets_updates_and_removes_reply_cap(tmp_path):
    mj = tmp_path / "models.json"
    pi.ensure_provider_entry(mj, PROXY_URL, "capped", 49152)
    pi.ensure_provider_entry(mj, PROXY_URL, "uncapped")
    models = json.loads(mj.read_text())["providers"]["eval-proxy"]["models"]
    assert models == [{"id": "capped", "maxTokens": 49152}, {"id": "uncapped"}]

    # Refresh metadata for an ID Pi already knows, then clear stale metadata.
    pi.ensure_provider_entry(mj, PROXY_URL, "capped", 32768)
    pi.ensure_provider_entry(mj, PROXY_URL, "capped")
    models = json.loads(mj.read_text())["providers"]["eval-proxy"]["models"]
    assert models == [{"id": "capped"}, {"id": "uncapped"}]


# ---------------------------------------------------------------------------
# The duck-typed prepare hook
# ---------------------------------------------------------------------------


def test_prepare_hook_called_when_defined_and_optional_otherwise(rig):
    script = write_script(
        rig.tmp_path,
        "pass_script.py",
        'open("output.txt", "w").write("READY")\n',
    )
    calls = []
    prep_adapter = fake_adapter(script)
    prep_adapter.prepare = lambda entry, proxy_url: calls.append((entry.tag, proxy_url))
    rig.adapters["fake-prep"] = prep_adapter
    rig.adapters["fake-plain"] = fake_adapter(script)  # no prepare attr — fine

    assert run_rig(rig, ["fake-prep", "fake-plain"]) == 0

    assert calls == [("toy-model:latest", f"http://127.0.0.1:{runner.PROXY_PORT}")]
    rows = resultslog.read(rig.results_path)
    assert [r["status"] for r in rows] == ["pass", "pass"]


def test_pi_prepare_dedups_per_tag(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(pi, "MODELS_JSON", tmp_path / "models.json")
    monkeypatch.setattr(pi, "_ensured", set())
    monkeypatch.setattr(
        pi,
        "ensure_provider_entry",
        lambda path, url, tag, max_tokens: calls.append((tag, max_tokens)),
    )
    entry = config.ModelEntry(
        name="m", tag="m:latest", backend="local", max_tokens=49152
    )

    pi.prepare(entry, PROXY_URL)
    pi.prepare(entry, PROXY_URL)  # repeat cell for the same tag — skipped

    assert calls == [("m:latest", 49152)]


def test_pi_prepare_regenerates_when_cap_changes(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(pi, "MODELS_JSON", tmp_path / "models.json")
    monkeypatch.setattr(pi, "_ensured", set())
    monkeypatch.setattr(
        pi,
        "ensure_provider_entry",
        lambda path, url, tag, max_tokens: calls.append(max_tokens),
    )
    entry = config.ModelEntry(
        name="m", tag="m:latest", backend="local", max_tokens=49152
    )
    pi.prepare(entry, PROXY_URL)
    pi.prepare(entry, PROXY_URL)
    entry.max_tokens = 32768
    pi.prepare(entry, PROXY_URL)
    assert calls == [49152, 32768]


# ---------------------------------------------------------------------------
# Preflight validation: a config typo never reaches the append-only log
# ---------------------------------------------------------------------------


def test_unknown_harness_is_config_error_before_any_row(tmp_path, capsys):
    tasks_dir = make_pack(tmp_path)
    models_toml = make_models_toml(tmp_path)
    results_path = tmp_path / "results.csv"

    rc = runner.run(
        models=["toy-model"],
        harnesses=["nope"],
        pack="toy-pack",
        models_toml=models_toml,
        tasks_dir=tasks_dir,
        results_path=results_path,
    )

    assert rc == 1
    assert not results_path.exists()  # no error rows written
    err = capsys.readouterr().err
    assert "nope" in err
    for harness_name in config.HARNESSES:
        assert harness_name in err


def test_host_override_is_rejected_before_any_row(tmp_path, capsys):
    """`host` parses from models.toml but nothing routes it — the proxy
    always forwards to the local daemon. A silent no-op would misattribute
    rows, so preflight rejects it loudly (decision: reject, don't wire)."""
    tasks_dir = make_pack(tmp_path)
    models_toml = tmp_path / "models.toml"
    models_toml.write_text(
        '["cloudy"]\n'
        'tag = "cloudy:latest"\n'
        'backend = "ollama-cloud"\n'
        'host = "https://ollama.com"\n'
    )
    results_path = tmp_path / "results.csv"

    rc = runner.run(
        models=["cloudy"],
        harnesses=["pi"],  # valid harness — the host check must fire first
        pack="toy-pack",
        models_toml=models_toml,
        tasks_dir=tasks_dir,
        results_path=results_path,
    )

    assert rc == 1
    assert not results_path.exists()  # config typo never reaches the log
    err = capsys.readouterr().err
    assert "'cloudy'" in err  # names the offending model
    assert "host" in err and "upstream" in err


# ---------------------------------------------------------------------------
# Memory preflight: warn when a model won't fit beside pinned residents
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("sysctl") is None,
    reason="requires macOS memory information from sysctl hw.memsize",
)
def test_memory_preflight_warns_when_model_wont_fit(monkeypatch, capsys):
    """Big model + ~30 GB of pinned residents on a 48 GB machine -> warning."""

    def fake_fetch(url, timeout=None):
        if url.endswith("/api/ps"):
            return {
                "models": [
                    {"name": "pinned-a:latest", "size_vram": 22 * 1024**3},
                    {"name": "pinned-b:latest", "size_vram": 8 * 1024**3},
                ]
            }
        return {"models": [{"name": "big-model:latest", "size": 17 * 1024**3}]}

    monkeypatch.setattr(ollamaapi, "fetch_json", fake_fetch)
    runner._memory_preflight("http://x", ["big-model"])
    err = capsys.readouterr().err
    assert "warning:" in err and "big-model" in err and "ollama stop" in err


def test_memory_preflight_quiet_when_model_fits(monkeypatch, capsys):
    def fake_fetch(url, timeout=None):
        if url.endswith("/api/ps"):
            return {"models": [{"name": "pinned-a:latest", "size_vram": 22 * 1024**3}]}
        return {"models": [{"name": "small:latest", "size": 2 * 1024**3}]}

    monkeypatch.setattr(ollamaapi, "fetch_json", fake_fetch)
    runner._memory_preflight("http://x", ["small"])
    assert capsys.readouterr().err == ""


def test_memory_preflight_silent_on_lookup_failure(monkeypatch, capsys):
    def boom(url, timeout=None):
        raise OSError("ollama down")

    monkeypatch.setattr(ollamaapi, "fetch_json", boom)
    runner._memory_preflight("http://x", ["anything"])  # must not raise
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "backend,resident", [("local", True), ("local", False), ("ollama-cloud", True)]
)
@pytest.mark.parametrize("authenticated", [False, True])
def test_memory_uses_selected_model_upstream(
    rig, monkeypatch, capsys, backend, resident, authenticated
):
    from proxy import LoggingProxy
    from test_proxy import free_port, stub_upstream

    def responder(size_gb, pinned_gb, include_model, key):
        def respond(handler):
            if (
                authenticated
                and handler.headers.get("Authorization") != f"Bearer {key}"
            ):
                handler.send_error(401)
                return
            if handler.path == "/api/ps":
                models = (
                    [
                        {
                            "name": "toy-model:latest",
                            "size_vram": size_gb * 1024**3,
                            "context_length": 64000,
                        }
                    ]
                    if include_model
                    else []
                )
                if pinned_gb:
                    models.append(
                        {"name": "pinned:latest", "size_vram": pinned_gb * 1024**3}
                    )
                payload = {"models": models}
            elif handler.path == "/api/tags":
                payload = {
                    "models": [
                        {
                            "name": "toy-model:latest",
                            "size": size_gb * 1024**3,
                            "digest": f"digest-{size_gb}",
                        }
                    ]
                }
            elif handler.path == "/api/show":
                payload = {
                    "details": {"format": "safetensors"},
                    "parameters": "num_ctx 32768\n",
                }
            elif handler.path == "/api/chat":
                payload = {
                    "message": {"role": "assistant", "content": "READY"},
                    "done": True,
                    "prompt_eval_count": 1,
                    "eval_count": 1,
                }
            else:
                handler.send_error(404)
                return
            body = json.dumps(payload).encode()
            handler.send_response(200)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)

        return respond

    real_run = runner.subprocess.run

    def run_process(argv, **kwargs):
        if argv == ["sysctl", "-n", "hw.memsize"]:
            return types.SimpleNamespace(stdout=str(48 * 1024**3))
        return real_run(argv, **kwargs)

    monkeypatch.setattr(runner.subprocess, "run", run_process)
    monkeypatch.setattr(runner, "LoggingProxy", LoggingProxy)
    monkeypatch.setattr(runner, "PROXY_PORT", free_port())
    monkeypatch.setattr(runner, "MEMORY_POLL_INTERVAL_S", 0.01)
    script = write_script(
        rig.tmp_path,
        "memory_route.py",
        """
import json,os,urllib.request
request=urllib.request.Request(os.environ['EVAL_TEST_URL']+'/api/chat',
    json.dumps({'model':'toy-model:latest','messages':[],'stream':False}).encode(),
    {'Content-Type':'application/json'})
with urllib.request.urlopen(request,timeout=5) as response:
    assert json.load(response)['message']['content']=='READY'
open('output.txt','w').write('READY')
""",
    )
    adapter = fake_adapter(script)
    command = adapter.command

    def routed_command(prompt, entry, url):
        argv, env = command(prompt, entry, url)
        env["EVAL_TEST_URL"] = url
        return argv, env

    adapter.command = routed_command
    rig.adapters["fake-memory"] = adapter
    with (
        stub_upstream(responder(2, 0, True, "default-key")) as (
            default_port,
            default_seen,
        ),
        stub_upstream(responder(17, 30, resident, "custom-key")) as (
            custom_port,
            custom_seen,
        ),
    ):
        monkeypatch.setattr(
            runner, "PROXY_UPSTREAM", f"http://127.0.0.1:{default_port}"
        )
        cloud_settings = "free_tier=true\n" if backend == "ollama-cloud" else ""
        default_credentials = (
            'api_key_env="EVAL_MEMORY_DEFAULT_KEY"\n' if authenticated else ""
        )
        custom_credentials = (
            'api_key_env="EVAL_MEMORY_CUSTOM_KEY"\n'
            if authenticated or backend == "ollama-cloud"
            else ""
        )
        monkeypatch.setenv("EVAL_MEMORY_DEFAULT_KEY", "default-key")
        monkeypatch.setenv("EVAL_MEMORY_CUSTOM_KEY", "custom-key")
        rig.models_toml.write_text(
            '[default]\ntag="toy-model:latest"\nbackend="local"\n'
            + default_credentials
            + f'[custom]\ntag="toy-model:latest"\nbackend="{backend}"\n'
            f'upstream="http://127.0.0.1:{custom_port}"\n'
            + cloud_settings
            + custom_credentials
        )
        assert (
            runner.run(
                ["default", "custom"],
                ["fake-memory"],
                "toy-pack",
                models_toml=rig.models_toml,
                tasks_dir=rig.tasks_dir,
                results_path=rig.results_path,
            )
            == 0
        )
        rows = resultslog.read(rig.results_path)
        assert [row["status"] for row in rows] == ["pass", "pass"]
        expected_custom = 17 * 1024 if backend == "local" and resident else None
        assert [row["peak_memory_mb"] for row in rows] == [2 * 1024, expected_custom]
        assert [row["model_digest"] for row in rows] == ["digest-2", "digest-17"]
        expected_context = (
            (64000 if resident else 32768) if backend == "local" else None
        )
        assert [row["context_length"] for row in rows] == [64000, expected_context]
        assert sum(request["path"] == "/api/chat" for request in default_seen) == 1
        assert sum(request["path"] == "/api/chat" for request in custom_seen) == 1
        assert any(request["path"] == "/api/ps" for request in custom_seen) == (
            backend == "local"
        )
        if authenticated:
            assert all(
                request["headers"].get("Authorization") == "Bearer default-key"
                for request in default_seen
            )
            assert all(
                request["headers"].get("Authorization") == "Bearer custom-key"
                for request in custom_seen
            )
        error = capsys.readouterr().err
        if backend == "local":
            assert "warning: toy-model:latest (~17.0 GB)" in error
            assert "pinned:latest" in error
        else:
            assert error == ""


# ---------------------------------------------------------------------------
# Metered cost computation — the escape hatch, unit-tested only
# ---------------------------------------------------------------------------


def _entry(backend, in_price=None, out_price=None):
    return config.ModelEntry(
        name="m",
        tag="m:latest",
        backend=backend,
        input_price_per_mtok=in_price,
        output_price_per_mtok=out_price,
    )


def test_cost_computed_for_metered_with_prices():
    e = _entry("metered", in_price=3.0, out_price=15.0)
    # 1M input at $3 + 200k output at $15 = 3.0 + 3.0
    assert runner._compute_cost(e, 1_000_000, 200_000) == 6.0


def test_cost_blank_for_subscription_flat_backends():
    for backend in ("local", "ollama-cloud"):
        e = _entry(backend, in_price=3.0, out_price=15.0)  # prices ignored
        assert runner._compute_cost(e, 1000, 1000) is None


def test_cost_blank_when_price_table_incomplete():
    e = _entry("metered", in_price=3.0)  # no output price
    assert runner._compute_cost(e, 1000, 1000) is None


def test_cost_blank_without_token_counts():
    e = _entry("metered", in_price=3.0, out_price=15.0)
    assert runner._compute_cost(e, None, None) is None


def test_metric_fields_blended_rate_on_burst_delivery():
    """Cloud burst shape: TTFB ≈ whole wall → blended rate, no bogus split."""
    snap = {
        "calls": 1,
        "prompt_tokens": 5000,
        "completion_tokens": 70,
        "wall_time_s": 2.0,
        "first_token_latencies": [1.9999],
        "errored_calls": 0,
    }
    fields = runner._metric_fields(snap)
    assert "prefill_tokens_per_sec" not in fields
    assert fields["decode_tokens_per_sec"] == pytest.approx(35.0, abs=0.1)


def test_mlx_row_records_engine_default_and_unapplied_context(rig, monkeypatch):
    rig.models_toml.write_text(rig.models_toml.read_text().replace("8192", "64000"))
    monkeypatch.setattr(
        runner.ollamaapi,
        "post_json",
        lambda *args, **kwargs: {
            "details": {"format": "safetensors"},
            "parameters": "num_ctx 64000\n",
            "thinking": {"values": [False, True]},
        },
    )
    monkeypatch.setattr(
        runner.ollamaapi,
        "fetch_json",
        lambda *args, **kwargs: {
            "models": [{"name": "toy-model:latest", "context_length": 64000}],
        },
    )
    script = write_script(
        rig.tmp_path, "mlx_pass.py", 'open("output.txt","w").write("READY")\n'
    )
    rig.adapters["fake-mlx"] = fake_adapter(script)
    assert run_rig(rig, ["fake-mlx"]) == 0
    row = resultslog.read(rig.results_path)[0]
    assert row["context_length"] == 64000
    assert (
        "context_override=not-applied:mlx-ignores-num_ctx,default=64000"
        in row["condition"]
    )
    assert row["temperature"] is None  # no observed settings application in the stub


@pytest.mark.parametrize("exit_code", [1, 2])
def test_unclassified_exit_is_infrastructure_error(rig, exit_code):
    script = write_script(
        rig.tmp_path,
        "outage.py",
        f'import sys\nprint("upstream connection refused", file=sys.stderr)\nsys.exit({exit_code})\n',
    )
    rig.adapters["outage"] = fake_adapter(script)
    assert run_rig(rig, ["outage"]) == 0
    row = resultslog.read(rig.results_path)[0]
    assert row["status"] == "error"
    assert f"exit code {exit_code}" in row["failure_reason"]
    assert "upstream connection refused" in row["failure_reason"]
    assert (
        rig.created[0] / "harness_stderr.txt"
    ).read_text().strip() == "upstream connection refused"


def test_explicit_model_termination_is_scored_failure(rig):
    script = write_script(
        rig.tmp_path,
        "limits.py",
        'import sys\nprint("agent terminated: LimitsExceeded",file=sys.stderr)\nsys.exit(2)\n',
    )
    adapter = fake_adapter(script)
    adapter.model_failure_exit_codes = (2,)
    rig.adapters["limited"] = adapter
    assert run_rig(rig, ["limited"]) == 0
    row = resultslog.read(rig.results_path)[0]
    assert (row["status"], row["failure_reason"]) == ("fail", "crash")


def test_runner_records_effective_timeout_schedule_and_route(rig):
    manifest = rig.tasks_dir / "toy_pack" / "toy_task" / "task.toml"
    manifest.write_text(manifest.read_text() + "agent_timeout_s = 60\n")
    script = write_script(
        rig.tmp_path, "ready.py", 'open("output.txt","w").write("READY")\n'
    )
    rig.adapters["ready"] = fake_adapter(script)
    assert (
        runner.run(
            ["toy-model"],
            ["ready"],
            "toy-pack",
            models_toml=rig.models_toml,
            tasks_dir=rig.tasks_dir,
            results_path=rig.results_path,
            agent_cap_s=90,
        )
        == 0
    )
    row = resultslog.read(rig.results_path)[0]
    metadata = json.loads(row["sampling_params"])
    assert metadata["route"] == "http://127.0.0.1:9"
    assert metadata["agent_timeouts"] == {"toy": 60}
    assert metadata["requested"] == {
        "context_length": 8192,
        "max_tokens": None,
        "temperature": 0.2,
        "thinking": None,
    }


def test_tier_timeout_and_thinking_overrides_are_recorded(rig, monkeypatch):
    import json
    import shutil

    pack_dir = rig.tasks_dir / "toy_pack"
    ladder_dir = rig.tasks_dir / "coding_python_ladder"
    pack_dir.rename(ladder_dir)
    (ladder_dir / "pack.toml").write_text(
        'id = "coding-python-ladder"\nversion = "1"\n'
    )
    task_dir = ladder_dir / "toy_task"
    task_dir.rename(ladder_dir / "t1_toy")
    task_dir = ladder_dir / "t1_toy"
    manifest = (
        (task_dir / "task.toml").read_text().replace('id = "toy"', 'id = "t1_toy"')
    )
    (task_dir / "task.toml").write_text(manifest + "agent_timeout_s = 50\n")
    shutil.copytree(task_dir, ladder_dir / "t2_toy")
    manifest = (
        (ladder_dir / "t2_toy" / "task.toml")
        .read_text()
        .replace('id = "t1_toy"', 'id = "t2_toy"')
        .replace("agent_timeout_s = 50", "agent_timeout_s = 70")
    )
    (ladder_dir / "t2_toy" / "task.toml").write_text(manifest)
    script = write_script(
        rig.tmp_path, "ready.py", 'open("output.txt","w").write("READY")\n'
    )
    rig.adapters["ready"] = fake_adapter(script)
    monkeypatch.setattr(
        runner,
        "_runtime_settings",
        lambda entry, _upstream: (
            {
                "context_length": None,
                "temperature": entry.temperature,
                "thinking": False,
            },
            {},
            [],
        ),
    )
    assert (
        runner.run(
            ["toy-model"],
            ["ready"],
            "coding-python-ladder",
            models_toml=rig.models_toml,
            tasks_dir=rig.tasks_dir,
            results_path=rig.results_path,
            t1_agent_timeout_s=10,
            t2_agent_timeout_s=20,
            thinking_override="off",
        )
        == 0
    )
    rows = resultslog.read(rig.results_path)
    assert [row["task"] for row in rows] == ["t1_toy", "t2_toy"]
    for row in rows:
        metadata = json.loads(row["sampling_params"])
        assert metadata["agent_timeouts"] == {"t1_toy": 10, "t2_toy": 20}
        assert metadata["overrides"] == {
            "t1_agent_timeout_s": 10,
            "t2_agent_timeout_s": 20,
            "thinking": "off",
        }
        assert metadata["requested"]["thinking"] == "off"
        assert "t1-agent-timeout=10" in row["condition"]
        assert "t2-agent-timeout=20" in row["condition"]
        assert "thinking=off" in row["condition"]


def test_tier_timeouts_from_pack_defaults_are_recorded(rig, monkeypatch):
    import shutil

    pack_dir = rig.tasks_dir / "toy_pack"
    ladder_dir = rig.tasks_dir / "coding_python_ladder"
    pack_dir.rename(ladder_dir)
    (ladder_dir / "pack.toml").write_text(
        'id = "coding-python-ladder"\nversion = "1"\n'
    )
    task_dir = ladder_dir / "toy_task"
    task_dir.rename(ladder_dir / "t1_toy")
    t1_dir = ladder_dir / "t1_toy"
    (t1_dir / "task.toml").write_text(
        (t1_dir / "task.toml").read_text().replace('id = "toy"', 'id = "t1_toy"')
        + "agent_timeout_s = 50\n"
    )
    shutil.copytree(t1_dir, ladder_dir / "t2_toy")
    (ladder_dir / "t2_toy" / "task.toml").write_text(
        (ladder_dir / "t2_toy" / "task.toml")
        .read_text()
        .replace('id = "t1_toy"', 'id = "t2_toy"')
        .replace("agent_timeout_s = 50", "agent_timeout_s = 70")
    )
    script = write_script(
        rig.tmp_path, "ready.py", 'open("output.txt","w").write("READY")\n'
    )
    rig.adapters["ready"] = fake_adapter(script)
    monkeypatch.setattr(
        runner,
        "_runtime_settings",
        lambda entry, _upstream: (
            {
                "context_length": None,
                "temperature": entry.temperature,
                "thinking": False,
            },
            {},
            [],
        ),
    )

    assert (
        runner.run(
            ["toy-model"],
            ["ready"],
            "coding-python-ladder",
            models_toml=rig.models_toml,
            tasks_dir=rig.tasks_dir,
            results_path=rig.results_path,
        )
        == 0
    )

    rows = resultslog.read(rig.results_path)
    assert [row["task"] for row in rows] == ["t1_toy", "t2_toy"]
    for row in rows:
        assert ";t1-agent-timeout=50;t2-agent-timeout=70" in row["condition"]


def test_requested_conditions_survive_runtime_settings_failure(rig, monkeypatch):
    import shutil

    pack_dir = rig.tasks_dir / "toy_pack"
    ladder_dir = rig.tasks_dir / "coding_python_ladder"
    pack_dir.rename(ladder_dir)
    (ladder_dir / "pack.toml").write_text(
        'id = "coding-python-ladder"\nversion = "1"\n'
    )
    task_dir = ladder_dir / "toy_task"
    task_dir.rename(ladder_dir / "t1_toy")
    t1_dir = ladder_dir / "t1_toy"
    (t1_dir / "task.toml").write_text(
        (t1_dir / "task.toml").read_text().replace('id = "toy"', 'id = "t1_toy"')
    )
    shutil.copytree(t1_dir, ladder_dir / "t2_toy")
    (ladder_dir / "t2_toy" / "task.toml").write_text(
        (ladder_dir / "t2_toy" / "task.toml")
        .read_text()
        .replace('id = "t1_toy"', 'id = "t2_toy"')
    )
    rig.adapters["mini-swe-agent"] = fake_adapter(rig.tmp_path / "unused.py")
    monkeypatch.setattr(
        StubProxy,
        "retain_mini_evidence",
        lambda self, ws, prompt: None,
        raising=False,
    )
    monkeypatch.setattr(
        runner,
        "_runtime_settings",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("capabilities unavailable")),
    )
    assert (
        runner.run(
            ["toy-model"],
            ["mini-swe-agent"],
            "coding-python-ladder",
            models_toml=rig.models_toml,
            tasks_dir=rig.tasks_dir,
            results_path=rig.results_path,
            mini_request_timeout_s=360,
            t1_agent_timeout_s=720,
            t2_agent_timeout_s=1080,
            thinking_override="off",
        )
        == 0
    )
    rows = resultslog.read(rig.results_path)
    assert len(rows) == 2
    for row in rows:
        metadata = json.loads(row["sampling_params"])
        assert metadata["mini_request_timeout_s"] == 360
        assert metadata["overrides"] == {
            "mini_request_timeout_s": 360,
            "t1_agent_timeout_s": 720,
            "t2_agent_timeout_s": 1080,
            "thinking": "off",
        }
        assert "mini-request-timeout=360" in row["condition"]
        assert "t1-agent-timeout=720" in row["condition"]
        assert "t2-agent-timeout=1080" in row["condition"]
        assert "thinking=off" in row["condition"]
        assert row["status"] == "error"


@pytest.mark.parametrize(
    "requested_timeout,effective_timeout,recorded_override",
    [(None, 120, {}), (5, 5, {"mini_request_timeout_s": 5})],
)
def test_mini_request_timeout_is_sent_and_recorded(
    rig, monkeypatch, requested_timeout, effective_timeout, recorded_override
):
    script = write_script(
        rig.tmp_path,
        "mini_env.py",
        'import os\nopen("timeout.txt", "w").write(os.environ["EVAL_MINI_REQUEST_TIMEOUT_S"])\nopen("output.txt", "w").write("READY")\n',
    )
    rig.adapters["mini-swe-agent"] = fake_adapter(script)
    monkeypatch.setattr(
        StubProxy, "retain_mini_evidence", lambda self, ws, prompt: None, raising=False
    )
    monkeypatch.setattr(
        StubProxy, "finish_mini_evidence", lambda self: None, raising=False
    )
    kwargs = {"mini_request_timeout_s": requested_timeout} if requested_timeout else {}
    assert (
        runner.run(
            ["toy-model"],
            ["mini-swe-agent"],
            "toy-pack",
            models_toml=rig.models_toml,
            tasks_dir=rig.tasks_dir,
            results_path=rig.results_path,
            keep_passing_workspaces=True,
            **kwargs,
        )
        == 0
    )
    row = resultslog.read(rig.results_path)[0]
    metadata = json.loads(row["sampling_params"])
    assert metadata["mini_request_timeout_s"] == effective_timeout
    assert metadata["overrides"] == recorded_override
    assert f"mini-request-timeout={effective_timeout}" in row["condition"]
    assert (rig.created[0] / "timeout.txt").read_text() == str(effective_timeout)


def test_mini_request_timeout_is_a_scored_failure_with_retry_policy_marker(
    rig, monkeypatch
):
    rig.adapters["mini-swe-agent"] = fake_adapter("unused")
    monkeypatch.setattr(
        StubProxy, "retain_mini_evidence", lambda *args: None, raising=False
    )
    monkeypatch.setattr(
        StubProxy, "finish_mini_evidence", lambda *args: None, raising=False
    )
    monkeypatch.setattr(runner, "_run_harness", lambda *args: ("request_timeout", ""))

    assert run_rig(rig, ["mini-swe-agent"]) == 0
    row = resultslog.read(rig.results_path)[0]
    metadata = json.loads(row["sampling_params"])
    assert (row["status"], row["failure_reason"]) == ("fail", "request_timeout")
    assert (
        row["condition"]
        == "protocol=3;mini-retry-policy=single-attempt-v1;mini-request-timeout=120"
    )
    assert metadata["protocol"] == 3
    assert metadata["mini_retry_policy"] == "single-attempt-v1"


def test_mini_request_timeout_rejects_other_harnesses_before_starting(rig, capsys):
    rig.adapters["ready"] = fake_adapter(write_script(rig.tmp_path, "ready.py", ""))
    assert (
        runner.run(
            ["toy-model"],
            ["ready"],
            "toy-pack",
            models_toml=rig.models_toml,
            tasks_dir=rig.tasks_dir,
            results_path=rig.results_path,
            mini_request_timeout_s=5,
        )
        == 1
    )
    assert (
        "applies only when every selected harness is mini-swe-agent"
        in capsys.readouterr().err
    )
    assert not rig.results_path.exists()
    assert not StubProxy.instances


@pytest.mark.parametrize("outcome", ["timeout", "crash", "ok"])
def test_proven_outage_without_model_response_is_infrastructure_error(
    rig, monkeypatch, outcome
):
    snapshot = StubMetrics().snapshot()
    snapshot.update(
        calls=0,
        model_responses=0,
        errored_calls=2,
        upstream_error="upstream HTTP 503: Service Unavailable",
    )
    monkeypatch.setattr(StubMetrics, "snapshot", lambda self: snapshot)
    rig.adapters["outage"] = fake_adapter("unused")
    monkeypatch.setattr(runner, "_run_harness", lambda *args: (outcome, ""))
    assert run_rig(rig, ["outage"]) == 0
    row = resultslog.read(rig.results_path)[0]
    assert row["status"] == "error"
    assert row["failure_reason"] == "upstream HTTP 503: Service Unavailable"


@pytest.mark.parametrize(
    "outcome,expected", [("timeout", "fail"), ("crash", "fail"), ("ok", "pass")]
)
@pytest.mark.parametrize("calls", [0, 1])
def test_accepted_model_response_preserves_scored_outcome(
    rig, monkeypatch, outcome, expected, calls
):
    snapshot = StubMetrics().snapshot()
    snapshot.update(
        calls=calls,
        model_responses=1,
        errored_calls=1,
        upstream_error="upstream HTTP 503: Service Unavailable",
    )
    monkeypatch.setattr(StubMetrics, "snapshot", lambda self: snapshot)
    rig.adapters["recovered"] = fake_adapter("unused")

    def harness(*args):
        (args[2] / "output.txt").write_text("READY")
        return outcome, ""

    monkeypatch.setattr(runner, "_run_harness", harness)
    assert run_rig(rig, ["recovered"]) == 0
    row = resultslog.read(rig.results_path)[0]
    assert row["status"] == expected
    assert row["failure_reason"] == (outcome if expected == "fail" else None)


@pytest.mark.parametrize(
    "failure",
    ["upstream connection failed: refused", "upstream HTTP 500: Server Error"],
)
def test_mini_upstream_error_after_completed_reply_remains_infrastructure_error(
    rig, monkeypatch, failure
):
    snapshot = StubMetrics().snapshot()
    snapshot.update(
        calls=1,
        model_responses=1,
        errored_calls=1,
        upstream_error=failure,
    )
    monkeypatch.setattr(StubMetrics, "snapshot", lambda self: snapshot)
    monkeypatch.setattr(
        StubProxy, "retain_mini_evidence", lambda *args: None, raising=False
    )
    monkeypatch.setattr(
        StubProxy, "finish_mini_evidence", lambda *args: None, raising=False
    )
    rig.adapters["mini-swe-agent"] = fake_adapter("unused")
    monkeypatch.setattr(runner, "_run_harness", lambda *args: ("request_timeout", ""))

    assert run_rig(rig, ["mini-swe-agent"]) == 0
    row = resultslog.read(rig.results_path)[0]
    assert (row["status"], row["failure_reason"]) == ("error", failure)


@pytest.mark.parametrize("path", ["/api/chat", "/v1/chat/completions", "/v1/messages"])
@pytest.mark.parametrize(
    "failure,stream",
    [
        ("refused", False),
        ("503", False),
        ("header-disconnect", False),
        ("header-disconnect", True),
    ],
)
def test_retrying_upstream_outage_at_agent_cap_is_not_scored(
    rig, monkeypatch, path, failure, stream
):
    import contextlib
    from proxy import LoggingProxy
    from test_proxy import free_port, stub_upstream

    def unavailable(handler):
        handler.send_response(200 if failure == "header-disconnect" else 503)
        handler.send_header(
            "Content-Length", "100" if failure == "header-disconnect" else "0"
        )
        handler.end_headers()
        if failure == "header-disconnect":
            handler.close_connection = True

    upstream = (
        contextlib.nullcontext((free_port(), []))
        if failure == "refused"
        else stub_upstream(unavailable)
    )
    with upstream as (port, received):
        monkeypatch.setattr(runner, "PROXY_UPSTREAM", f"http://127.0.0.1:{port}")
        monkeypatch.setattr(runner, "PROXY_PORT", free_port())
        monkeypatch.setattr(runner, "LoggingProxy", LoggingProxy)
        monkeypatch.setattr(runner, "_digest_map", lambda *args: {})
        monkeypatch.setattr(runner, "_memory_preflight", lambda *args: None)
        monkeypatch.setattr(
            runner, "_runtime_settings", lambda *args: ({"temperature": 0.2}, {}, [])
        )
        script = write_script(
            rig.tmp_path,
            "retrying.py",
            """
import json, os, time, urllib.request
while True:
    try:
        request = urllib.request.Request(os.environ["EVAL_TEST_URL"],
                    json.dumps({"model": "m", "messages": [], "stream": os.environ["EVAL_TEST_STREAM"] == "true"}).encode(),
                    {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=0.2) as response:
            response.read()
    except Exception:
        time.sleep(0.02)
""",
        )
        adapter = fake_adapter(script)
        original = adapter.command

        def command(prompt, entry, url):
            argv, env = original(prompt, entry, url)
            env["EVAL_TEST_URL"] = url + path
            env["EVAL_TEST_STREAM"] = str(stream).lower()
            return argv, env

        adapter.command = command
        rig.adapters["retrying"] = adapter
        assert (
            runner.run(
                ["toy-model"],
                ["retrying"],
                "toy-pack",
                models_toml=rig.models_toml,
                tasks_dir=rig.tasks_dir,
                results_path=rig.results_path,
                agent_cap_s=1,
            )
            == 0
        )
    row = resultslog.read(rig.results_path)[0]
    assert row["status"] == "error"
    reason = {
        "503": "upstream HTTP 503",
        "refused": "upstream connection failed",
        "header-disconnect": "upstream response failed",
    }[failure]
    assert reason in row["failure_reason"]
    assert row["completion_tokens"] is None
    if failure == "503":
        assert len([request for request in received if request["method"] == "POST"]) > 1


def test_opencode_limits_separate_mlx_measurements_and_error_replacement(
    rig, monkeypatch
):
    import report
    from harnesses import opencode

    monkeypatch.setattr(opencode, "RUNTIME", rig.tmp_path / "opencode")
    monkeypatch.setattr(
        runner,
        "_runtime_settings",
        lambda *args: (
            {"temperature": 0.2, "thinking": None, "context_length": None},
            {"context_length": 64000},
            ["context_override=not-applied:mlx-ignores-num_ctx,default=64000"],
        ),
    )
    rig.models_toml.write_text(
        rig.models_toml.read_text()
        + '[other-model]\ntag="toy-model:latest"\nbackend="local"\ncontext_length=32768\ntemperature=0.2\n'
    )
    script = write_script(
        rig.tmp_path,
        "opencode_limits.py",
        """
import json, os, sys
config = json.loads(os.environ["OPENCODE_CONFIG_CONTENT"])
limit = config["provider"]["eval-proxy"]["models"]["toy-model:latest"]["limit"]["context"]
if limit == 8192:
    sys.exit(1)
open("output.txt", "w").write("READY")
""",
    )
    adapter = fake_adapter(script)
    adapter.condition = opencode.condition
    emitted = []

    def command(prompt, entry, url):
        _, env = opencode.command(prompt, entry, url)
        emitted.append(json.loads(env["OPENCODE_CONFIG_CONTENT"]))
        return [sys.executable, str(script)], env

    adapter.command = command
    rig.adapters["opencode"] = adapter
    assert (
        runner.run(
            ["toy-model", "other-model"],
            ["opencode"],
            "toy-pack",
            models_toml=rig.models_toml,
            tasks_dir=rig.tasks_dir,
            results_path=rig.results_path,
        )
        == 0
    )
    rows = resultslog.read(rig.results_path)
    assert [row["status"] for row in rows] == ["error", "pass"]
    assert [
        config["provider"]["eval-proxy"]["models"]["toy-model:latest"]["limit"][
            "context"
        ]
        for config in emitted
    ] == [8192, 32768]
    assert rows[0]["condition"] != rows[1]["condition"]
    cells = report._aggregate(rows)
    assert len(cells["cells"]) == 2
    assert all(
        cell["measurement"]["context_length"] == 64000 for cell in cells["cells"]
    )
    assert cells["error_notice"] is not None


# ---------------------------------------------------------------------------
# --aid: one primary aid file, staged for the agent and gone before grading
# ---------------------------------------------------------------------------

import aid as aid_mod


def make_aids(tmp_path):
    aids_dir = tmp_path / "aids"
    (aids_dir / "self-check").mkdir(parents=True)
    (aids_dir / "self-check" / "AGENTS.md").write_text("check your work\n")
    (aids_dir / "py-skill").mkdir()
    (aids_dir / "py-skill" / "SKILL.md").write_text(
        "---\nname: py-skill\ndescription: x\n---\nuse decimal\n"
    )
    (aids_dir / "page-check").mkdir()
    (aids_dir / "page-check" / "SKILL.md").write_text(
        "---\nname: page-check\ndescription: inspect pages\n---\nrun page_check.py\n"
    )
    (aids_dir / "page-check" / "page_check.py").write_text("print('checked')\n")
    return aids_dir


def aid_adapter(script_path, calls, stray=()):
    """Fake pi: records command() kwargs, and runs the script in the workspace."""

    def command(prompt, entry, proxy_url, aid=None):
        calls.append(aid)
        return [sys.executable, str(script_path)], dict(os.environ)

    return types.SimpleNamespace(
        command=command,
        version=lambda: "fake 1.0",
        condition=lambda entry: "pi-settings=abc;protocol=4",
        stray_context_files=lambda ws: list(stray),
    )


# Records what the agent can see, then writes the correct artifact.
SEE_AID_SCRIPT = textwrap.dedent(
    """\
    import json, os
    seen = sorted(n for n in os.listdir(".") if n != "tmp")
    skill = os.path.join(".aid-skills", "py-skill", "SKILL.md")
    page_skill = os.path.join(".aid-skills", "page-check", "SKILL.md")
    open("seen.json", "w").write(json.dumps({
        "agents": open("AGENTS.md").read() if os.path.exists("AGENTS.md") else None,
        "skill": open(skill).read() if os.path.exists(skill) else None,
        "page_skill": open(page_skill).read() if os.path.exists(page_skill) else None,
        "page_check": open("page_check.py").read() if os.path.exists("page_check.py") else None,
        "listing": seen,
    }))
    open("output.txt", "w").write("READY")
    """
)


def run_aided(rig, aid, pack="toy-pack", aids_dir=None, **kwargs):
    return runner.run(
        models=["toy-model"],
        harnesses=["pi"],
        pack=pack,
        models_toml=rig.models_toml,
        tasks_dir=rig.tasks_dir,
        aid=aid,
        aids_dir=aids_dir or make_aids(rig.tmp_path),
        **kwargs,
    )


def test_no_aid_run_is_unchanged(rig, monkeypatch):
    monkeypatch.setattr(runner, "RESULTS_PATH", rig.results_path)
    calls = []
    script = write_script(rig.tmp_path, "see.py", SEE_AID_SCRIPT)
    rig.adapters["pi"] = aid_adapter(script, calls)

    assert run_rig(rig, ["pi"], keep_passing_workspaces=True) == 0

    row = resultslog.read(rig.results_path)[0]
    assert calls == [None]  # no aid argument reached the adapter
    assert row["condition"] == "pi-settings=abc;protocol=4"
    seen = json.loads((rig.created[0] / "seen.json").read_text())
    assert seen["agents"] is None and seen["skill"] is None
    assert not (rig.tmp_path / "aid-results.csv").exists()


def test_context_aid_is_staged_tagged_and_removed_before_grading(rig, monkeypatch):
    aid_path = rig.tmp_path / "aid-results.csv"
    monkeypatch.setattr(runner, "RESULTS_PATH", rig.results_path)
    calls = []
    script = write_script(rig.tmp_path, "see.py", SEE_AID_SCRIPT)
    rig.adapters["pi"] = aid_adapter(script, calls)

    assert run_aided(rig, "self-check", keep_passing_workspaces=True) == 0

    row = resultslog.read(aid_path)[0]
    digest = aid_mod.resolve("self-check", rig.tmp_path / "aids").digest
    assert row["condition"] == f"pi-settings=abc;protocol=4;aid=self-check;aid-digest={digest}"
    assert row["status"] == "pass"
    ws = rig.created[0]
    seen = json.loads((ws / "seen.json").read_text())
    assert seen["agents"] == "check your work\n"
    assert seen["skill"] is None
    assert calls[0][0] == "context" and calls[0][1].name == "AGENTS.md"
    # Gone once the agent finished: graders and the kept workspace never hold it.
    assert not (ws / "AGENTS.md").exists()
    assert not (ws / ".aid-skills").exists()
    assert not (rig.tmp_path / "results.csv").exists()


def test_skill_aid_stages_only_the_skill(rig, monkeypatch):
    aid_path = rig.tmp_path / "aid-results.csv"
    monkeypatch.setattr(runner, "RESULTS_PATH", rig.results_path)
    calls = []
    script = write_script(rig.tmp_path, "see.py", SEE_AID_SCRIPT)
    rig.adapters["pi"] = aid_adapter(script, calls)

    assert run_aided(rig, "py-skill", keep_passing_workspaces=True) == 0

    row = resultslog.read(aid_path)[0]
    assert ";aid=py-skill;aid-digest=" in row["condition"]
    ws = rig.created[0]
    seen = json.loads((ws / "seen.json").read_text())
    assert seen["agents"] is None
    assert seen["skill"].startswith("---\nname: py-skill")
    assert calls[0][0] == "skill" and calls[0][1].name == "py-skill"
    assert not (ws / ".aid-skills").exists()


def test_page_check_aid_stages_companion_command_and_removes_it_before_grading(rig, monkeypatch):
    aid_path = rig.tmp_path / "aid-results.csv"
    monkeypatch.setattr(runner, "RESULTS_PATH", rig.results_path)
    monkeypatch.setattr(aid_mod, "verify_page_check_runtime", lambda: None)
    pack_toml = rig.tasks_dir / "toy_pack" / "pack.toml"
    pack_toml.write_text('id = "playground-build-v4"\nversion = "1"\n')
    (rig.tasks_dir / "toy_pack" / "toy_task" / "grade.py").write_text(
        textwrap.dedent(
            """\
            import json, sys
            from pathlib import Path

            ws = Path(sys.argv[1])
            staged = (ws / "page_check.py").exists() or (ws / ".aid-skills" / "page-check" / "SKILL.md").exists()
            if staged:
                print(json.dumps({"status": "fail", "failure_reason": "aid_files_present"}))
            elif (ws / "output.txt").read_text().strip() == "READY":
                print(json.dumps({"status": "pass", "failure_reason": ""}))
            else:
                print(json.dumps({"status": "fail", "failure_reason": "wrong_answer"}))
            """
        )
    )
    calls = []
    script = write_script(rig.tmp_path, "see.py", SEE_AID_SCRIPT)
    rig.adapters["pi"] = aid_adapter(script, calls)
    aids_dir = make_aids(rig.tmp_path)

    assert run_aided(
        rig,
        "page-check",
        pack="playground-build-v4",
        aids_dir=aids_dir,
        keep_passing_workspaces=True,
    ) == 0

    rows = resultslog.read(aid_path)
    first_row = rows[0]
    assert first_row["status"] == "pass"
    aid = aid_mod.resolve("page-check", aids_dir)
    assert first_row["condition"].endswith(f";aid=page-check;aid-digest={aid.digest}")
    ws = rig.created[0]
    seen = json.loads((ws / "seen.json").read_text())
    assert seen["page_check"] == "print('checked')\n"
    assert seen["page_skill"].startswith("---\nname: page-check")
    assert calls[0][0] == "skill" and calls[0][1].name == "page-check"
    assert not (ws / "page_check.py").exists()
    assert not (ws / ".aid-skills").exists()

    companion = aids_dir / "page-check" / "page_check.py"
    companion.write_text("print('updated')\n")
    assert run_aided(
        rig,
        "page-check",
        pack="playground-build-v4",
        aids_dir=aids_dir,
        keep_passing_workspaces=True,
    ) == 0

    rows = resultslog.read(aid_path)
    assert len(rows) == 2
    assert rows[1]["status"] == "pass"
    assert rows[1]["condition"] != first_row["condition"]


def test_page_check_aid_is_refused_outside_v4_pack(rig, monkeypatch, capsys):
    monkeypatch.setattr(runner, "RESULTS_PATH", rig.results_path)
    monkeypatch.setattr(aid_mod, "verify_page_check_runtime", lambda: pytest.fail("runtime should not be checked"))
    rig.adapters["pi"] = aid_adapter(Path("unused"), [])

    assert run_aided(rig, "page-check") == 1
    assert "requires --pack playground-build-v4" in capsys.readouterr().err
    assert not (rig.tmp_path / "aid-results.csv").exists()


def test_page_check_partial_staging_is_cleaned_on_error(rig, monkeypatch):
    aid_path = rig.tmp_path / "aid-results.csv"
    monkeypatch.setattr(runner, "RESULTS_PATH", rig.results_path)
    monkeypatch.setattr(aid_mod, "verify_page_check_runtime", lambda: None)
    pack_toml = rig.tasks_dir / "toy_pack" / "pack.toml"
    pack_toml.write_text('id = "playground-build-v4"\nversion = "1"\n')
    rig.adapters["pi"] = aid_adapter(Path("unused"), [])

    def fail_after_companion_write(_aid, workspace):
        (workspace / "page_check.py").write_text("partial staging")
        raise OSError("skill staging failed")

    monkeypatch.setattr(aid_mod, "stage", fail_after_companion_write)

    assert run_aided(rig, "page-check", pack="playground-build-v4") == 0

    row = resultslog.read(aid_path)[0]
    assert row["status"] == "error"
    assert row["failure_reason"] == "skill staging failed"
    assert not (rig.created[0] / "page_check.py").exists()


@pytest.mark.parametrize("failure", ["poller_start", "aid_cleanup"])
def test_memory_poller_cleanup_is_independent_of_aid_cleanup(rig, monkeypatch, failure):
    aid_path = rig.tmp_path / "aid-results.csv"
    monkeypatch.setattr(runner, "RESULTS_PATH", rig.results_path)
    monkeypatch.setattr(aid_mod, "verify_page_check_runtime", lambda: None)
    pack_toml = rig.tasks_dir / "toy_pack" / "pack.toml"
    pack_toml.write_text('id = "playground-build-v4"\nversion = "1"\n')
    script = write_script(rig.tmp_path, "see.py", SEE_AID_SCRIPT)
    rig.adapters["pi"] = aid_adapter(script, [])

    class Poller:
        stopped = False

        def start(self):
            if failure == "poller_start":
                raise RuntimeError("poller start failed")

        def stop(self):
            self.stopped = True

    poller = Poller()
    monkeypatch.setattr(runner, "_MemoryPoller", lambda *_args: poller)
    if failure == "aid_cleanup":
        def fail_unstage(*_args):
            assert poller.stopped
            raise OSError("aid cleanup failed")

        monkeypatch.setattr(aid_mod, "unstage", fail_unstage)

    assert run_aided(rig, "page-check", pack="playground-build-v4") == 0

    row = resultslog.read(aid_path)[0]
    assert row["status"] == "error"
    if failure == "poller_start":
        assert row["failure_reason"] == "poller start failed"
        assert not poller.stopped
    else:
        assert row["failure_reason"] == "aid cleanup failed"
        assert poller.stopped


def test_aid_stages_only_named_companions(rig, tmp_path):
    aids_dir = make_aids(rig.tmp_path)
    (aids_dir / "page-check" / "unrelated.txt").write_text("extra")
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    aid = aid_mod.resolve("page-check", aids_dir)
    (aids_dir / "page-check" / "SKILL.md").write_text("changed skill\n")
    (aids_dir / "page-check" / "page_check.py").write_text("changed companion\n")
    staged = aid_mod.stage(aid, workspace)

    assert staged.name == "page-check"
    assert (staged / "SKILL.md").read_text().startswith("---\nname: page-check")
    assert (workspace / "page_check.py").read_text() == "print('checked')\n"
    assert not (workspace / "unrelated.txt").exists()
    (workspace / "AGENTS.md").write_text("unrelated context")
    aid_mod.unstage(workspace, aid)
    assert not (workspace / "page_check.py").exists()
    assert (workspace / "AGENTS.md").read_text() == "unrelated context"


def test_aid_unstage_attempts_all_removals_and_surfaces_failures(rig, tmp_path):
    aids_dir = make_aids(rig.tmp_path)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    aid = aid_mod.resolve("page-check", aids_dir)
    aid_mod.stage(aid, workspace)
    skill_directory = workspace / ".aid-skills"
    shutil.rmtree(skill_directory)
    skill_directory.write_text("unremovable staged location")
    (workspace / "AGENTS.md").write_text("unrelated context")

    with pytest.raises(OSError):
        aid_mod.unstage(workspace, aid)

    assert skill_directory.is_file()
    assert not (workspace / "page_check.py").exists()
    assert (workspace / "AGENTS.md").read_text() == "unrelated context"


def test_context_aid_stages_resolved_bytes(rig, tmp_path):
    aids_dir = make_aids(rig.tmp_path)
    aid = aid_mod.resolve("self-check", aids_dir)
    source = aids_dir / "self-check" / "AGENTS.md"
    original = source.read_bytes()
    source.write_text("changed context\n")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    skill_location = workspace / ".aid-skills"
    skill_location.write_text("unrelated skill location")

    staged = aid_mod.stage(aid, workspace)

    assert staged.read_bytes() == original
    aid_mod.unstage(workspace, aid)
    assert skill_location.read_text() == "unrelated skill location"


def test_explicit_results_path_is_refused_for_aid(rig, monkeypatch, capsys):
    monkeypatch.setattr(runner, "RESULTS_PATH", rig.results_path)
    script = write_script(rig.tmp_path, "see.py", SEE_AID_SCRIPT)
    rig.adapters["pi"] = aid_adapter(script, [])

    assert run_aided(rig, "self-check", results_path=rig.results_path) == 1

    assert "always write to their own file" in capsys.readouterr().err
    assert not rig.results_path.exists()
    assert not (rig.tmp_path / "aid-results.csv").exists()


def test_unknown_aid_is_refused_before_any_row(rig, monkeypatch, capsys):
    monkeypatch.setattr(runner, "RESULTS_PATH", rig.results_path)
    script = write_script(rig.tmp_path, "see.py", SEE_AID_SCRIPT)
    rig.adapters["pi"] = aid_adapter(script, [])

    assert run_aided(rig, "nope") == 1

    err = capsys.readouterr().err
    assert "unknown aid 'nope'" in err and "self-check" in err and "py-skill" in err
    assert not (rig.tmp_path / "aid-results.csv").exists()
    assert rig.created == []


def test_aid_refused_for_non_pi_harness(rig, monkeypatch, capsys):
    monkeypatch.setattr(runner, "RESULTS_PATH", rig.results_path)
    script = write_script(rig.tmp_path, "see.py", SEE_AID_SCRIPT)
    rig.adapters["fake-pass"] = fake_adapter(script)

    code = runner.run(
        models=["toy-model"], harnesses=["fake-pass"], pack="toy-pack",
        models_toml=rig.models_toml, tasks_dir=rig.tasks_dir,
        aid="self-check",
        aids_dir=make_aids(rig.tmp_path),
    )

    assert code == 1
    assert "only when every selected harness is pi" in capsys.readouterr().err
    assert not (rig.tmp_path / "aid-results.csv").exists()


def test_context_aid_refused_when_other_context_file_in_reach(rig, monkeypatch):
    monkeypatch.setattr(runner, "RESULTS_PATH", rig.results_path)
    script = write_script(rig.tmp_path, "see.py", SEE_AID_SCRIPT)
    rig.adapters["pi"] = aid_adapter(script, [], stray=[Path("/elsewhere/AGENTS.md")])

    assert run_aided(rig, "self-check") == 0

    row = resultslog.read(rig.tmp_path / "aid-results.csv")[0]
    assert row["status"] == "error"
    assert "aid_not_isolated" in row["failure_reason"]


@pytest.mark.parametrize(
    "pack, night_name, sent",
    [
        ("coding-python", None, "evals-coding-python/runner"),
        ("coding-python", "", "evals-coding-python/runner"),
        (
            "coding-python",
            "nightshift-evals-nightly-manifest/runner",
            "nightshift-evals-nightly-manifest/runner",
        ),
        ("toy-pack", None, None),
    ],
)
def test_every_request_of_a_run_carries_the_job_name(
    rig, monkeypatch, pack, night_name, sent
):
    """Intent: Switchboard can tell who is asking, on the runner's own checks
    and on the harness's model calls; a pack with no registered name is still
    sent. Names are copied from Switchboard's registry, and SWITCHBOARD_CALLER
    is what Nightshift hands a night job."""
    from proxy import LoggingProxy
    from test_proxy import free_port, stub_upstream

    def respond(handler):
        body = json.dumps(
            {
                "models": [],
                "details": {"format": "gguf"},
                "message": {"role": "assistant", "content": "ok"},
                "done": True,
            }
        ).encode()
        handler.send_response(200)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    if night_name is not None:
        monkeypatch.setenv("SWITCHBOARD_CALLER", night_name)
    (rig.tasks_dir / "toy_pack" / "pack.toml").write_text(
        f'id = "{pack}"\nversion = "1"\n'
    )
    monkeypatch.setattr(runner, "LoggingProxy", LoggingProxy)
    monkeypatch.setattr(runner, "PROXY_PORT", free_port())
    script = write_script(
        rig.tmp_path,
        "one_call.py",
        f"""
import json,urllib.request
urllib.request.urlopen(urllib.request.Request(
    'http://127.0.0.1:{runner.PROXY_PORT}/v1/chat/completions',
    json.dumps({{'model':'toy-model:latest','messages':[{{'role':'user','content':'hi'}}]}}).encode(),
    {{'Content-Type':'application/json'}}),timeout=10).read()
open('output.txt','w').write('READY')
""",
    )
    rig.adapters["fake"] = fake_adapter(script)
    with stub_upstream(respond) as (port, seen):
        monkeypatch.setattr(runner, "PROXY_UPSTREAM", f"http://127.0.0.1:{port}")
        assert runner.run(
            ["toy-model"],
            ["fake"],
            pack,
            models_toml=rig.models_toml,
            tasks_dir=rig.tasks_dir,
            results_path=rig.results_path,
        ) == 0

    assert resultslog.read(rig.results_path)[0]["status"] == "pass"
    assert {"/api/tags", "/api/show", "/api/chat"} <= {r["path"] for r in seen}
    assert {r["headers"].get("X-Switchboard-Caller") for r in seen} == {sent}
