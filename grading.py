"""The grader-subprocess engine: loads a task manifest, runs its grade.py
against a workspace, and translates the outcome into the pass/fail/error
taxonomy.

The engine stays ignorant of task internals - it only knows two contracts:
the task.toml manifest shape, and the JSON verdict line a grade.py must
print to stdout. Everything task-specific (what "correct" means) lives in
the task's own grade.py, never here.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from config import ConfigError

def pytest_interpreter():
    """Select and verify an interpreter once; never trust PATH's python3."""
    candidates = ["/opt/homebrew/Caskroom/miniforge/base/bin/python3", sys.executable]
    for candidate in candidates:
        try:
            check = subprocess.run([candidate, "-c", "import pytest"], capture_output=True, timeout=10)
            if check.returncode == 0:
                return candidate
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


_VALID_STATUSES = {"pass", "fail", "error"}


@dataclass
class Task:
    id: str
    prompt_text: str
    artifacts: list[str]
    timeout_s: int
    seed_paths: list[Path]
    path: Path
    agent_timeout_s: int = 600


@dataclass
class Verdict:
    status: str
    failure_reason: str
    duration_s: float | None = field(default=None, compare=False)  # seconds the grade.py run took


def load_task(task_dir: str | Path) -> Task:
    """Parse task.toml into a Task, resolving prompt/seed paths against the
    task directory. Malformed or incomplete manifests raise ConfigError
    naming the exact file, same convention as config.load_models.
    """
    task_dir = Path(task_dir)
    manifest_path = task_dir / "task.toml"
    try:
        with manifest_path.open("rb") as f:
            raw = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{manifest_path}: malformed TOML ({e})") from e
    except FileNotFoundError as e:
        raise ConfigError(f"{manifest_path}: task manifest not found") from e

    try:
        task_id = raw["id"]
        prompt_file = raw["prompt"]
        artifacts = raw["artifacts"]
        timeout_s = raw["timeout_s"]
        seeds = raw["seeds"]
    except KeyError as e:
        raise ConfigError(
            f"{manifest_path}: missing required field {e.args[0]!r}"
        ) from e

    agent_timeout_s = raw.get("agent_timeout_s", 600)
    if type(agent_timeout_s) is not int or agent_timeout_s <= 0:
        raise ConfigError(f"{manifest_path}: agent_timeout_s must be a positive integer")
    prompt_path = task_dir / prompt_file
    try:
        prompt_text = prompt_path.read_text()
    except FileNotFoundError as e:
        raise ConfigError(
            f"{manifest_path}: prompt file {prompt_path} not found"
        ) from e

    return Task(
        id=task_id,
        prompt_text=prompt_text,
        artifacts=artifacts,
        timeout_s=timeout_s,
        seed_paths=[task_dir / seed for seed in seeds],
        path=task_dir,
        agent_timeout_s=agent_timeout_s,
    )


def grade(task: Task, workspace_dir: str | Path) -> Verdict:
    """Run grade.py and stamp the verdict with how long the check took."""
    started = time.monotonic()
    verdict = _grade(task, workspace_dir)
    verdict.duration_s = round(time.monotonic() - started, 2)
    return verdict


def _grade(task: Task, workspace_dir: str | Path) -> Verdict:
    """Run the task's grade.py against workspace_dir and return a Verdict.

    grade.py runs as `python3 grade.py <workspace_dir>` with
    cwd=workspace_dir - model code imported during grading that does
    relative-path I/O must land in the temp workspace, never in the
    checked-in tasks/ tree (graders resolve their own assets via
    Path(__file__).parent, so they don't need cwd=task dir). It runs in its
    own process group (start_new_session=True) so a timeout can kill the
    whole tree - model-written code the grader executes can hang or fork,
    and a lone-pid kill would leave orphans running.

    The Popen is used as a context manager so its stdout/stderr pipe fds
    are closed on every path, including the timeout-kill one.
    """
    interpreter = sys.executable
    if task.id == "write_tests":
        interpreter = pytest_interpreter()
        if interpreter is None:
            return Verdict("error", "pytest_missing")
    grade_script = (task.path / "grade.py").resolve()
    workspace_dir = Path(workspace_dir).resolve()
    with subprocess.Popen(
        [interpreter, str(grade_script), str(workspace_dir)],
        cwd=workspace_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=task.timeout_s)
        except subprocess.TimeoutExpired:
            kill_process_group(proc)
            return Verdict("fail", "timeout")

    (workspace_dir / "grader_stdout.txt").write_text(stdout)
    (workspace_dir / "grader_stderr.txt").write_text(stderr)
    if proc.returncode != 0:
        # A grader that crashes is an infra bug, not a model shortfall.
        return Verdict("error", "grader_crash")

    return _parse_verdict(stdout)


def kill_process_group(proc: subprocess.Popen) -> None:
    """SIGKILL the process's whole session/group, then reap it.

    start_new_session=True made proc the leader of a fresh session, so its
    pgid equals its pid; any children it spawned without their own
    start_new_session inherit that pgid and die with it too.
    """
    try:
        pgid = os.getpgid(proc.pid)
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass  # already gone
    proc.wait()


def _parse_verdict(stdout: str) -> Verdict:
    """Take the LAST stdout line that parses as a valid verdict (JSON dict
    with a recognized status). Stray non-verdict lines are tolerated and
    ignored - model code the grader imports in-process can print() at
    import time, and that must not flip a real verdict into grader_crash.
    No valid verdict line anywhere is still a grader bug, not a verdict.
    """
    for line in reversed(stdout.splitlines()):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("status") in _VALID_STATUSES:
            return Verdict(data["status"], data.get("failure_reason", ""))

    return Verdict("error", "grader_crash")
