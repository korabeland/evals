"""Reference and rejection checks for the interactive Playground v4 pages."""

import json
import subprocess
import sys
from pathlib import Path

import config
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


def _grade_fixtures_once():
    fixtures = sorted({*TASK_FIXTURES.values(), "known_bad"})
    workspaces = {name: str(FIXTURES / name) for name in fixtures}
    script = """
import json
import sys
from playwright.sync_api import sync_playwright
from tasks.web_build.grader_support import _browser, _grade_in_browser

workspaces = json.loads(sys.argv[1])
with sync_playwright() as playwright:
    browser = _browser(playwright)
    try:
        results = {
            name: _grade_in_browser(
                workspace,
                require_input=True,
                require_animation=True,
                input_steps=3,
                browser=browser,
            )
            for name, workspace in workspaces.items()
        }
    finally:
        browser.close()
print(json.dumps(results))
"""
    result = subprocess.run(
        [sys.executable, "-c", script, json.dumps(workspaces)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_v4_pack_is_separate_and_has_nine_rung_tasks():
    packs = config.discover_packs(ROOT / "tasks")
    pack = packs["playground-build-v4"]
    assert pack.version == "1"
    assert [task.id for task in runner._load_pack_tasks(pack, None)] == list(TASK_FIXTURES)
    assert packs["playground-build"].version == "3"


def test_each_task_accepts_a_rung_reference_and_rejects_the_known_bad_case():
    results = _grade_fixtures_once()
    for task_id, fixture in TASK_FIXTURES.items():
        good = results[fixture]
        assert good["status"] == "pass", (task_id, good)
        assert good["input_changed_fraction"] >= 0.05
        assert len(good["input_step_fractions"]) == 3
        assert all(fraction >= 0.03 for fraction in good["input_step_fractions"])
        assert good["animation_changed_fraction"] >= 0.05

        bad = results["known_bad"]
        assert bad["status"] == "fail", (task_id, bad)
        assert len(bad["input_step_fractions"]) == 3
        assert bad["input_step_fractions"][0] >= 0.03
        assert all(fraction < 0.03 for fraction in bad["input_step_fractions"][1:])
        assert {
            "no_input_response_step_2",
            "no_input_response_step_3",
        }.issubset(bad["details"])
        assert bad["animation_changed_fraction"] >= 0.05
