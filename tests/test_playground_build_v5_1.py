"""The v5.1 pack: v5 plus one task note, with everything else identical to v5."""

import contextlib
import io
import json
import runpy
import sys
import types
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TASKS_ROOT = ROOT / "tasks"
sys.path.insert(0, str(TASKS_ROOT))

import config
import grading
import runner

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
    assert v5_1.id == "playground-build-v5.1"
    assert v5_1.path == V5_1 and v5.path == V5
    assert v5_1.version == v5.version
    assert v5_1.grade_late_timeouts is v5.grade_late_timeouts is True
    assert list(_tasks("playground-build-v5.1")) == list(_tasks("playground-build-v5"))


def test_v5_1_task_settings_and_grader_entrypoints_match_v5(tmp_path):
    v5, v5_1 = _tasks("playground-build-v5"), _tasks("playground-build-v5.1")
    for task_id, old in v5.items():
        new = v5_1[task_id]
        assert (new.artifacts, new.timeout_s, new.agent_timeout_s) == (
            old.artifacts, old.timeout_s, old.agent_timeout_s
        ), task_id
        assert [p.name for p in new.seed_paths] == [p.name for p in old.seed_paths], task_id
        workspace = tmp_path / task_id
        old_call = _run_grader_entrypoint(old.path / "grade.py", workspace)
        new_call = _run_grader_entrypoint(new.path / "grade.py", workspace)
        assert new_call == old_call, task_id
        assert new_call[0] == (str(workspace),), task_id
        assert new_call[2] == {"status": "fail", "failure_reason": "stub_failure"}, task_id


def _run_grader_entrypoint(grader_path, workspace):
    calls = []
    support = types.ModuleType("web_build.grader_support")

    def record_call(*args, **kwargs):
        calls.append((args, kwargs))
        return {"status": "fail", "failure_reason": "stub_failure"}

    support.grade = record_call
    package = types.ModuleType("web_build")
    package.__path__ = [str(TASKS_ROOT / "web_build")]

    previous_path = sys.path[:]
    try:
        with patch.dict(sys.modules, {"web_build": package, "web_build.grader_support": support}):
            with patch.object(sys, "argv", [str(grader_path), str(workspace)]):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    runpy.run_path(str(grader_path), run_name="__main__")
    finally:
        sys.path[:] = previous_path
    assert len(calls) == 1
    verdict = json.loads(output.getvalue().splitlines()[-1])
    return calls[0][0], calls[0][1], verdict


def test_v5_1_prompts_match_v5_with_note_inserted():
    v5, v5_1 = _tasks("playground-build-v5"), _tasks("playground-build-v5.1")
    for task_id, old in v5.items():
        new = v5_1[task_id]
        assert NOTE not in old.prompt_text, task_id
        assert old.prompt_text.count(STOP_LINE) == 1, task_id
        assert new.prompt_text.count(NOTE) == 1, task_id
        assert new.prompt_text.count(STOP_LINE) == 1, task_id
        assert new.prompt_text == old.prompt_text.replace(STOP_LINE, f"{NOTE}\n\n{STOP_LINE}"), task_id


def test_grading_engine_reads_stub_verdict(tmp_path):
    task_dir = tmp_path / "stub_task"
    task_dir.mkdir()
    (task_dir / "task.toml").write_text(
        'id = "stub"\nprompt = "prompt.md"\nartifacts = []\ntimeout_s = 5\nseeds = []\n'
    )
    (task_dir / "prompt.md").write_text("stub")
    (task_dir / "grade.py").write_text(
        'import json\nprint(json.dumps({"status": "fail", "failure_reason": "stub_failure"}))\n'
    )
    task = grading.load_task(task_dir)
    assert grading.grade(task, tmp_path) == grading.Verdict("fail", "stub_failure")
