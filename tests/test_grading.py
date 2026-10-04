"""Tests for grading.py: the grader-subprocess engine.

All tests here use a throwaway toy task built fresh in tmp_path - never the
real create_file task, which gets its own coverage in
test_graders_coding_python.py. This file only proves the engine's contract:
manifest loading, verdict parsing, and the error/fail/pass taxonomy.
"""

import os
import subprocess
import time

import pytest

from config import ConfigError
from grading import Task, Verdict, grade, load_task


def _write_toy_task(tmp_path, name, grade_py_body, timeout_s=5):
    """Build a minimal task directory: task.toml + prompt.md + grade.py."""
    task_dir = tmp_path / name
    task_dir.mkdir()
    (task_dir / "task.toml").write_text(
        f"""
id = "{name}"
prompt = "prompt.md"
artifacts = ["dummy.txt"]
timeout_s = {timeout_s}
seeds = []
"""
    )
    (task_dir / "prompt.md").write_text("Do nothing. This is a toy task.\n")
    (task_dir / "grade.py").write_text(grade_py_body)
    return task_dir


def test_load_task_parses_manifest(tmp_path):
    task_dir = _write_toy_task(
        tmp_path,
        "toy",
        "import json\nprint(json.dumps({'status': 'pass', 'failure_reason': ''}))\n",
    )

    task = load_task(task_dir)

    assert task.id == "toy"
    assert task.prompt_text == "Do nothing. This is a toy task.\n"
    assert task.artifacts == ["dummy.txt"]
    assert task.timeout_s == 5
    assert task.seed_paths == []
    assert task.path == task_dir


def test_task_requires_an_explicit_grader_directory():
    with pytest.raises(TypeError, match="path"):
        Task(id="toy", prompt_text="", artifacts=[], timeout_s=5, seed_paths=[])


def test_load_task_malformed_toml_names_the_path(tmp_path):
    task_dir = tmp_path / "broken"
    task_dir.mkdir()
    (task_dir / "task.toml").write_text("this is not [valid toml")

    with pytest.raises(ConfigError) as exc_info:
        load_task(task_dir)

    assert str(task_dir / "task.toml") in str(exc_info.value)


def test_grader_pass_verdict_passes_through(tmp_path):
    task_dir = _write_toy_task(
        tmp_path,
        "toy_pass",
        "import json\n"
        "print(json.dumps({'status': 'pass', 'failure_reason': ''}))\n",
    )
    workspace = tmp_path / "workspace_pass"
    workspace.mkdir()

    task = load_task(task_dir)
    verdict = grade(task, workspace)

    assert verdict == Verdict("pass", "")


def test_grader_that_raises_is_grader_crash(tmp_path):
    task_dir = _write_toy_task(
        tmp_path,
        "toy_raise",
        "raise RuntimeError('boom')\n",
    )
    workspace = tmp_path / "workspace_raise"
    workspace.mkdir()

    task = load_task(task_dir)
    verdict = grade(task, workspace)

    # A grader bug is infra, not a model failure - it must never look like
    # the model's own fail/wrong_answer.
    assert verdict == Verdict("error", "grader_crash")


def test_grader_printing_garbage_is_grader_crash(tmp_path):
    # Garbage-only stdout: no line anywhere parses as a verdict.
    task_dir = _write_toy_task(
        tmp_path,
        "toy_garbage",
        "print('not json at all, just noise')\n",
    )
    workspace = tmp_path / "workspace_garbage"
    workspace.mkdir()

    task = load_task(task_dir)
    verdict = grade(task, workspace)

    assert verdict == Verdict("error", "grader_crash")


def test_stray_stdout_lines_tolerated_verdict_wins(tmp_path):
    # Model code imported in-process by a grader can print() at import time.
    # Stray non-verdict lines must be ignored; the verdict line still counts.
    task_dir = _write_toy_task(
        tmp_path,
        "toy_stray",
        "import json\n"
        "print('hello from model code at import')\n"
        "print('another stray line')\n"
        "print(json.dumps({'status': 'fail', 'failure_reason': 'wrong_answer'}))\n",
    )
    workspace = tmp_path / "workspace_stray"
    workspace.mkdir()

    task = load_task(task_dir)
    verdict = grade(task, workspace)

    assert verdict == Verdict("fail", "wrong_answer")


def test_last_valid_verdict_line_wins(tmp_path):
    # If several lines parse as verdicts (should not happen, but stray model
    # output could coincidentally be verdict-shaped), the LAST one - the
    # grader's own final print - is the verdict.
    task_dir = _write_toy_task(
        tmp_path,
        "toy_last_wins",
        "import json\n"
        "print(json.dumps({'status': 'fail', 'failure_reason': 'wrong_answer'}))\n"
        "print(json.dumps({'status': 'pass', 'failure_reason': ''}))\n",
    )
    workspace = tmp_path / "workspace_last_wins"
    workspace.mkdir()

    task = load_task(task_dir)
    verdict = grade(task, workspace)

    assert verdict == Verdict("pass", "")


def test_grader_runs_with_cwd_in_workspace_not_task_dir(tmp_path):
    # Model code imported during grading may do relative-path I/O; it must
    # land in the throwaway workspace, never in the checked-in task dir.
    task_dir = _write_toy_task(
        tmp_path,
        "toy_cwd",
        "import json\n"
        "with open('relative_artifact.txt', 'w') as f:\n"
        "    f.write('written via a relative path')\n"
        "print(json.dumps({'status': 'pass', 'failure_reason': ''}))\n",
    )
    workspace = tmp_path / "workspace_cwd"
    workspace.mkdir()

    task = load_task(task_dir)
    verdict = grade(task, workspace)

    assert verdict == Verdict("pass", "")
    assert (workspace / "relative_artifact.txt").exists()
    assert not (task_dir / "relative_artifact.txt").exists()


def test_grader_timeout_kills_process_group_no_orphan(tmp_path):
    # This grader spawns a detached-looking child (`sleep 60`) and then
    # sleeps itself, well past the 1s task timeout. If the engine only
    # killed the grader's own pid, the child sleeper would be orphaned and
    # keep running - the point of this test is to prove it doesn't.
    grade_py_body = (
        "import subprocess, time\n"
        "child = subprocess.Popen(['sleep', '60'])\n"
        "with open('child_pid.txt', 'w') as f:\n"
        "    f.write(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    task_dir = _write_toy_task(tmp_path, "toy_timeout", grade_py_body, timeout_s=1)
    workspace = tmp_path / "workspace_timeout"
    workspace.mkdir()

    task = load_task(task_dir)

    start = time.monotonic()
    verdict = grade(task, workspace)
    elapsed = time.monotonic() - start

    assert verdict == Verdict("fail", "timeout")
    # Should return promptly once the 1s timeout fires, not wait for the 60s
    # sleeps to finish on their own.
    assert elapsed < 10

    # The grader wrote child_pid.txt via a relative path, so it lands in the
    # workspace (the grader subprocess cwd), not the task dir.
    child_pid_file = workspace / "child_pid.txt"
    assert child_pid_file.exists(), "grader didn't get far enough to spawn its child"
    child_pid = int(child_pid_file.read_text())

    # The child sleeper must be dead - no orphan left behind by the kill.
    # It may briefly linger as a zombie waiting to be reaped by launchd
    # after reparenting, so poll for a moment instead of asserting instantly.
    assert _process_gone(child_pid, timeout_s=5), (
        f"child sleeper pid {child_pid} is still alive - orphaned process"
    )


def _process_gone(pid, timeout_s):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        ps = subprocess.run(
            ["ps", "-p", str(pid), "-o", "state="],
            capture_output=True,
            text=True,
        )
        state = ps.stdout.strip()
        if not state or state.startswith("Z"):
            return True
        time.sleep(0.2)
    return False


def test_pytest_interpreter_ignores_removed_environment_override(tmp_path, monkeypatch):
    import grading
    monkeypatch.setenv('EVAL_PYTEST_PYTHON', str(tmp_path / 'absent-python'))
    interpreter = grading.pytest_interpreter()
    assert interpreter is not None
    result = subprocess.run([interpreter, '-c', 'import pytest'], capture_output=True, timeout=10)
    assert result.returncode == 0
