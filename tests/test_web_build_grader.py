"""End-to-end checks for the deterministic headless browser grader."""

import json
import shutil
from pathlib import Path

import pytest

from grading import Verdict, grade, load_task
import config
import runner


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "web_build"
PACK = ROOT / "tasks" / "web_build"


def test_pack_is_discovered_with_four_tasks():
    pack = config.discover_packs(ROOT / "tasks")["web-build"]

    assert [task.id for task in runner._load_pack_tasks(pack, None)] == [
        "t1_canvas_card",
        "t2_animated_orbit",
        "t3_mouse_orbit",
        "t4_ascii_pyramid",
    ]


@pytest.mark.parametrize(
    ("fixture", "task_dir"),
    [
        ("good_static", "t1_canvas_card"),
        ("good_interactive", "t3_mouse_orbit"),
        ("good_animated", "t2_animated_orbit"),
        ("good_sparse_interactive", "t4_ascii_pyramid"),
        ("good_equal_brightness_colors", "t1_canvas_card"),
        ("good_transparent_canvas", "t1_canvas_card"),
        ("good_held_drag", "t3_mouse_orbit"),
        ("good_bordered_canvas", "t1_canvas_card"),
        ("good_faint_transparent_canvas", "t1_canvas_card"),
        ("good_css_opacity_canvas", "t1_canvas_card"),
        ("good_flipped_canvas", "t1_canvas_card"),
        ("good_css_background_alpha_canvas", "t1_canvas_card"),
        ("good_ancestor_transformed_canvas", "t1_canvas_card"),
        ("good_perspective_individual_transform_canvas", "t1_canvas_card"),
    ],
)
def test_known_good_pages_pass(tmp_path, fixture, task_dir):
    workspace = tmp_path / "workspace"
    shutil.copytree(FIXTURES / fixture, workspace)

    verdict = grade(load_task(PACK / task_dir), workspace)

    assert verdict == Verdict("pass", "")
    grader_output = json.loads((workspace / "grader_stdout.txt").read_text().splitlines()[-1])
    assert grader_output["canvas_variance"] >= 20
    if task_dir in {"t3_mouse_orbit", "t4_ascii_pyramid"}:
        assert grader_output["input_changed_fraction"] >= 0.05


@pytest.mark.parametrize(
    ("fixture", "task_dir", "detail"),
    [
        ("broken_blank", "t1_canvas_card", "blank_canvas"),
        ("broken_invisible", "t1_canvas_card", "blank_canvas"),
        ("broken_occluded", "t1_canvas_card", "blank_canvas"),
        ("broken_no_input", "t3_mouse_orbit", "no_input_response"),
        ("broken_blink_no_input", "t3_mouse_orbit", "no_input_response"),
        ("broken_css_pulse_no_input", "t3_mouse_orbit", "no_input_response"),
        ("broken_waapi_pulse_no_input", "t3_mouse_orbit", "no_input_response"),
        ("broken_input_callback_error", "t3_mouse_orbit", "page.exception"),
        ("broken_console_error", "t1_canvas_card", "console.error"),
        ("broken_remote", "t1_canvas_card", "remote_request"),
        ("broken_remote_websocket", "t1_canvas_card", "remote_websocket"),
        ("broken_remote_worker_websocket", "t1_canvas_card", "remote_websocket"),
        ("good_static", "t2_animated_orbit", "animation_not_observed"),
    ],
)
def test_deliberately_broken_pages_fail(tmp_path, fixture, task_dir, detail):
    workspace = tmp_path / "workspace"
    shutil.copytree(FIXTURES / fixture, workspace)

    verdict = grade(load_task(PACK / task_dir), workspace)

    assert verdict.status == "fail"
    grader_output = json.loads((workspace / "grader_stdout.txt").read_text().splitlines()[-1])
    assert detail in grader_output["details"]
    if fixture == "broken_remote":
        assert grader_output["remote_requests"] == ["https://example.com/data.json"]
    if fixture == "broken_remote_websocket":
        assert grader_output["remote_websockets"] == ["wss://example.com/socket"]
    if fixture == "broken_remote_worker_websocket":
        assert any(url.startswith("wss://example.com") for url in grader_output["remote_websockets"])
