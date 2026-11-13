"""Reference and rejection checks for the interactive Playground v4 pages."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import config
from grading import load_task
import runner

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / "tasks" / "playground_build_v4"
FIXTURES = ROOT / "tests" / "fixtures" / "playground_build_v4"
TASK_FIXTURES = {
    "t1_triangle_orbit": "pascal_triangle",
    "t2_depth_lights": "pascal_triangle",
    "t3_row_scrubber": "pascal_triangle",
    "t4_bottle_breeze": "bay_bottle",
    "t5_bearing_control": "bay_bottle",
    "t6_sail_trim": "bay_bottle",
    "t7_regatta_clock": "bay_regatta",
    "t8_buoy_course": "bay_regatta",
    "t9_rival_helm": "bay_regatta",
}


def _grade(task_id, fixture, tmp_path):
    workspace = tmp_path / f"{task_id}-{fixture}"
    shutil.copytree(FIXTURES / fixture, workspace)
    task = load_task(PACK / task_id)
    result = subprocess.run(
        [sys.executable, str(task.path / "grade.py"), str(workspace)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_v4_pack_is_separate_and_has_nine_rung_tasks():
    packs = config.discover_packs(ROOT / "tasks")
    pack = packs["playground-build-v4"]
    assert pack.version == "1"
    assert [task.id for task in runner._load_pack_tasks(pack, None)] == list(TASK_FIXTURES)
    assert packs["playground-build"].version == "3"


def test_each_task_accepts_a_rung_reference_and_rejects_the_known_bad_case(tmp_path):
    for task_id, fixture in TASK_FIXTURES.items():
        good = _grade(task_id, fixture, tmp_path)
        assert good["status"] == "pass", (task_id, good)
        assert good["input_changed_fraction"] >= 0.025
        assert len(good["input_step_fractions"]) == 3
        assert all(fraction >= 0.025 for fraction in good["input_step_fractions"])
        assert good["animation_changed_fraction"] >= 0.05

        bad = _grade(task_id, "known_bad", tmp_path)
        assert bad["status"] == "fail", (task_id, bad)
        assert len(bad["input_step_fractions"]) == 3
        assert bad["input_step_fractions"][0] >= 0.025
        assert all(fraction < 0.025 for fraction in bad["input_step_fractions"][1:])
        assert {
            "no_input_response_step_2",
            "no_input_response_step_3",
        }.issubset(bad["details"])
        assert bad["animation_changed_fraction"] >= 0.05
