"""The v5.1 pack: v5 plus one task note, with everything else identical to v5."""

import contextlib
import io
import os
import runpy
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TASKS_ROOT = ROOT / "tasks"
sys.path.insert(0, str(TASKS_ROOT))

import config
import grading
import runner
import web_build.grader_support as grader_support

V5 = ROOT / "tasks" / "playground_build_v5"
V5_1 = ROOT / "tasks" / "playground_build_v5_1"
STOP_LINE = "Finish when the three files are written. No closing summary is needed."
NOTE = (
    "Make the response to input easy to see. A mouse drag must visibly change "
    "a large part of the scene, not just a small corner of it."
)


def _tasks(pack_id):
    packs = config.discover_packs(TASKS_ROOT)
    return {task.id: task for task in runner._load_pack_tasks(packs[pack_id], None)}


def test_v5_1_is_its_own_pack_with_v5_settings_and_task_ids():
    packs = config.discover_packs(TASKS_ROOT)
    v5, v5_1 = packs["playground-build-v5"], packs["playground-build-v5.1"]
    assert v5_1.path == V5_1 and v5.path == V5
    assert v5_1.version == v5.version
    assert v5_1.grade_late_timeouts is v5.grade_late_timeouts is True
    assert list(_tasks("playground-build-v5.1")) == list(_tasks("playground-build-v5"))


def test_v5_1_task_settings_and_grader_entrypoints_match_v5():
    v5, v5_1 = _tasks("playground-build-v5"), _tasks("playground-build-v5.1")
    for task_id, old in v5.items():
        new = v5_1[task_id]
        assert (new.artifacts, new.timeout_s, new.agent_timeout_s) == (
            old.artifacts, old.timeout_s, old.agent_timeout_s
        ), task_id
        assert [p.name for p in new.seed_paths] == [p.name for p in old.seed_paths], task_id
        old_kwargs = _run_grader_entrypoint(old.path / "grade.py", old.path)
        new_kwargs = _run_grader_entrypoint(new.path / "grade.py", new.path)
        assert new_kwargs == old_kwargs, task_id


def _run_grader_entrypoint(grader_path, workspace):
    calls = []

    def record_call(*args, **kwargs):
        calls.append((args, kwargs))
        return {"status": "pass"}

    previous_path = sys.path[:]
    try:
        with patch.object(grader_support, "grade", record_call):
            with patch.object(sys, "argv", [str(grader_path), str(workspace)]):
                with contextlib.redirect_stdout(io.StringIO()):
                    runpy.run_path(str(grader_path), run_name="__main__")
    finally:
        sys.path[:] = previous_path
    assert len(calls) == 1
    return calls[0][1]


def test_runner_delivers_v5_1_prompts_to_harness(tmp_path, monkeypatch):
    delivered = []
    tasks = _tasks("playground-build-v5.1")
    script = tmp_path / "stub_harness.py"
    script.write_text("pass\n")
    adapter = type("StubAdapter", (), {
        "version": staticmethod(lambda: "stub"),
        "command": staticmethod(lambda prompt, entry, proxy_url: (
            delivered.append(prompt) or [sys.executable, str(script)], dict(os.environ)
        )),
    })
    monkeypatch.setattr(runner, "get_adapter", lambda _name: adapter)
    monkeypatch.setattr(runner, "LoggingProxy", lambda *args, **kwargs: _StubProxy())
    monkeypatch.setattr(config, "HARNESSES", {"stub": "stub"})
    monkeypatch.setattr(runner, "_digest_map", lambda *args, **kwargs: {})
    monkeypatch.setattr(runner, "_memory_preflight", lambda *args, **kwargs: None)
    monkeypatch.setattr(grading, "grade", lambda task, workspace: grading.Verdict("pass", ""))
    models = tmp_path / "models.toml"
    models.write_text(
        '["stub-model"]\ntag = "stub-model"\nbackend = "local"\ncontext_length = 8192\n'
    )

    assert runner.run(
        models=["stub-model"],
        harnesses=["stub"],
        pack="playground-build-v5.1",
        models_toml=models,
        tasks_dir=TASKS_ROOT,
        results_path=tmp_path / "results.csv",
    ) == 0
    assert len(delivered) == len(tasks)
    assert all(prompt.count(NOTE) == 1 for prompt in delivered)
    assert all(prompt.rstrip("\n").endswith(STOP_LINE) for prompt in delivered)


class _StubProxy:
    def __init__(self):
        self.metrics = type("Metrics", (), {"reset": lambda self: None, "snapshot": lambda self: {}})()
        self.applied_settings = set()
        self.request_settings = {}
        self.applied_max_tokens = set()
        self.unsupported_settings = set()
        self.native_settings = False
        self.reasoning_provider = None

    def start(self):
        pass

    def stop(self):
        pass
