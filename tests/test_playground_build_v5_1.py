"""The v5.1 pack: v5 plus one task note, with everything else identical to v5."""

import sys
from pathlib import Path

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
    assert v5_1.path == V5_1 and v5.path == V5
    assert v5_1.version == v5.version
    assert v5_1.grade_late_timeouts is v5.grade_late_timeouts is True
    assert list(_tasks("playground-build-v5.1")) == list(_tasks("playground-build-v5"))


def test_v5_1_task_settings_and_graders_match_v5():
    v5, v5_1 = _tasks("playground-build-v5"), _tasks("playground-build-v5.1")
    for task_id, old in v5.items():
        new = v5_1[task_id]
        assert (new.artifacts, new.timeout_s, new.agent_timeout_s) == (
            old.artifacts, old.timeout_s, old.agent_timeout_s
        ), task_id
        assert [p.name for p in new.seed_paths] == [p.name for p in old.seed_paths], task_id
        assert (new.path / "grade.py").read_bytes() == (old.path / "grade.py").read_bytes(), task_id
        assert (new.path / "task.toml").read_bytes() == (old.path / "task.toml").read_bytes(), task_id


def test_only_v5_1_prompts_carry_the_note_and_otherwise_equal_v5():
    v5, v5_1 = _tasks("playground-build-v5"), _tasks("playground-build-v5.1")
    for task_id, old in v5.items():
        new = v5_1[task_id]
        assert NOTE not in old.prompt_text, task_id
        assert new.prompt_text.count(NOTE) == 1, task_id
        assert new.prompt_text.rstrip("\n").endswith(STOP_LINE), task_id
        assert new.prompt_text == old.prompt_text.replace(STOP_LINE, f"{NOTE}\n\n{STOP_LINE}"), task_id
