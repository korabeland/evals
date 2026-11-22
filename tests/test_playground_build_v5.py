"""The v5 pack: its shape, its prompts, and the after-use check (G4)."""

import json
import subprocess
import sys
from pathlib import Path

import config
import runner

ROOT = Path(__file__).resolve().parents[1]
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


def test_every_v5_prompt_ends_with_the_stop_line_and_names_no_bottle():
    for task in TASKS:
        text = (V5 / task / "prompt.md").read_text()
        assert text.rstrip("\n").endswith(STOP_LINE), task
        assert text.count(STOP_LINE) == 1
        if task not in ("t1_triangle_orbit", "t9_rival_helm"):
            assert "bottle" not in text or "Do not put the water inside a bottle" in text, task


def test_anchor_prompts_equal_v4_apart_from_the_stop_line():
    for task in ("t1_triangle_orbit", "t9_rival_helm"):
        v4 = (V4 / task / "prompt.md").read_text().rstrip("\n")
        assert (V5 / task / "prompt.md").read_text() == f"{v4}\n\n{STOP_LINE}\n"


def test_v5_task_settings_match_v4_and_every_grader_turns_on_the_after_use_check():
    for task in TASKS:
        manifest = (V5 / task / "task.toml").read_text()
        assert manifest.replace(task, "X") == (V4 / "t1_triangle_orbit" / "task.toml").read_text().replace("t1_triangle_orbit", "X")
        grader = (V5 / task / "grade.py").read_text()
        assert "check_after_input=True" in grader and "animation_min_fraction=0.01" in grader
        assert "settle" not in grader  # G2 was not adopted; see docs/playground-build.md


def test_v4_graders_are_untouched_by_v5_options():
    for grader in V4.glob("*/grade.py"):
        assert "check_after_input" not in grader.read_text()


def test_after_use_check_fails_a_page_that_goes_blank_after_the_last_drag():
    script = """
import json, sys
from playwright.sync_api import sync_playwright
from tasks.web_build.grader_support import _browser, _grade_in_browser
path = sys.argv[1]
with sync_playwright() as p:
    b = _browser(p)
    try:
        out = {flag: _grade_in_browser(path, require_input=True, require_animation=True, input_steps=3,
                                       animation_min_fraction=0.01, browser=b, check_after_input=flag)
               for flag in (False, True)}
    finally:
        b.close()
print(json.dumps(out))
"""
    run = subprocess.run(
        [sys.executable, "-c", script, str(FIXTURES / "playground_build_v5" / "breaks_after_use")],
        cwd=ROOT, capture_output=True, text=True, timeout=180,
    )
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout)
    assert result["false"]["status"] == "pass"
    assert result["true"]["status"] == "fail" and "blank_after_input" in result["true"]["details"]


def test_after_use_check_passes_a_healthy_page():
    script = """
import json, sys
from tasks.web_build.grader_support import grade
print(json.dumps(grade(sys.argv[1], require_input=True, require_animation=True, animation_min_fraction=0.01,
                       input_steps=3, check_after_input=True)))
"""
    run = subprocess.run(
        [sys.executable, "-c", script, str(FIXTURES / "playground_build_v4" / "pascal_triangle")],
        cwd=ROOT, capture_output=True, text=True, timeout=180,
    )
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout)["status"] == "pass"
