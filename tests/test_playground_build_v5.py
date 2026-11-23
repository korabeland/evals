"""The v5 pack: its shape, its prompts, and the after-use check (G4)."""

import contextlib
import io
import json
import runpy
import shutil
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASKS_ROOT = ROOT / "tasks"
sys.path.insert(0, str(TASKS_ROOT))

import config
import grading
import runner
import web_build.grader_support as grader_support

V4 = ROOT / "tasks" / "playground_build_v4"
V5 = ROOT / "tasks" / "playground_build_v5"
FIXTURES = ROOT / "tests" / "fixtures"
STOP_LINE = "Finish when the three files are written. No closing summary is needed."
TASKS = [
    "t1_triangle_orbit", "t2_pyramid_controls", "t3_row_scrubber", "t4_open_water_boat",
    "t5_bearing_control", "t6_sail_trim", "t8_race_course", "t9_rival_helm",
]


def test_v5_is_its_own_pack_with_late_grading_on_and_v4_without():
    packs = config.discover_packs(ROOT / "tasks")
    assert packs["playground-build-v5"].grade_late_timeouts is True
    assert packs["playground-build-v4"].grade_late_timeouts is False
    assert [t.id for t in runner._load_pack_tasks(packs["playground-build-v5"], None)] == TASKS


def _v5_tasks():
    packs = config.discover_packs(ROOT / "tasks")
    return {task.id: task for task in runner._load_pack_tasks(packs["playground-build-v5"], None)}


def test_every_v5_emitted_task_prompt_ends_with_the_stop_line():
    tasks = _v5_tasks()
    for task_id, task in tasks.items():
        assert task.prompt_text.rstrip("\n").endswith(STOP_LINE), task_id
        assert task.prompt_text.count(STOP_LINE) == 1, task_id
    assert "Do not put the water inside a bottle" in tasks["t4_open_water_boat"].prompt_text


def test_anchor_prompts_equal_v4_apart_from_the_stop_line():
    for task in ("t1_triangle_orbit", "t9_rival_helm"):
        v4 = grading.load_task(V4 / task).prompt_text.rstrip("\n")
        v5 = _v5_tasks()[task].prompt_text
        assert v5 == f"{v4}\n\n{STOP_LINE}\n"


def test_v5_task_settings_match_v4_and_every_grader_turns_on_the_after_use_check():
    baseline = grading.load_task(V4 / "t1_triangle_orbit")
    for task in TASKS:
        normalized = grading.load_task(V5 / task)
        assert (normalized.artifacts, normalized.timeout_s, normalized.agent_timeout_s) == (
            baseline.artifacts, baseline.timeout_s, baseline.agent_timeout_s
        )
        assert [path.name for path in normalized.seed_paths] == [path.name for path in baseline.seed_paths]
        kwargs = _run_grader_entrypoint(normalized.path / "grade.py", V5)
        assert kwargs["check_after_input"] is True
        assert kwargs["animation_min_fraction"] == 0.01
        assert kwargs["input_steps"] == 3
        if task == "t3_row_scrubber":
            assert kwargs["startup_wait_ms"] == 2200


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


def test_v4_grader_entrypoints_keep_default_after_use_and_startup_checks():
    for grader_path in V4.glob("*/grade.py"):
        kwargs = _run_grader_entrypoint(grader_path, V4)
        assert kwargs.get("check_after_input", False) is False
        assert kwargs.get("startup_wait_ms", 700) == 700


def test_after_use_check_fails_a_page_that_goes_blank_after_the_last_drag(tmp_path):
    source = FIXTURES / "playground_build_v5" / "breaks_after_use"
    v4_fixture = shutil.copytree(source, tmp_path / "breaks-after-use-v4")
    v5_fixture = shutil.copytree(source, tmp_path / "breaks-after-use-v5")
    v4 = grading.grade(grading.load_task(V4 / "t1_triangle_orbit"), v4_fixture)
    v5_task = _v5_tasks()["t1_triangle_orbit"]
    run = subprocess.run(
        [sys.executable, str(v5_task.path / "grade.py"), str(v5_fixture)],
        capture_output=True,
        check=True,
        text=True,
    )
    v5_result = json.loads(run.stdout.splitlines()[-1])
    v5 = SimpleNamespace(status=v5_result["status"], failure_reason=v5_result["failure_reason"])
    assert v4.status == "pass"
    diagnostics = v5_result.get("after_input_diagnostics", {})
    sample = diagnostics.get("sample", {})
    assert v5.status == "fail" and v5.failure_reason == "blank_after_input", (
        f"v5 grader result={json.dumps(v5_result, sort_keys=True)}; "
        f"fixture state={diagnostics.get('fixture_state')!r}; "
        f"final after-input sample variance={sample.get('variance')!r}, "
        f"displayed-content count={sample.get('displayed_content_count')!r}"
    )


def test_after_use_check_passes_a_healthy_page(tmp_path):
    task = _v5_tasks()["t3_row_scrubber"]
    fixture = shutil.copytree(
        FIXTURES / "playground_build_v4" / "pascal_triangle",
        tmp_path / "pascal-triangle",
    )
    verdict = grading.grade(task, fixture)
    assert verdict.status == "pass"
