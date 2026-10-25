"""End-to-end checks for the deterministic headless browser grader."""

import json
import os
import signal
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from grading import Verdict, grade, load_task
import config
import runner
from tasks.web_build import grader_support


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


def test_canvas_visibility_uses_content_geometry_and_displayed_contrast(tmp_path):
    bordered = tmp_path / "bordered"
    shutil.copytree(FIXTURES / "good_bordered_canvas", bordered)
    (bordered / "app.js").write_text(
        "const ctx=document.querySelector('canvas').getContext('2d');"
        "ctx.fillStyle='#ffd889';ctx.fillRect(100,200,20,180);"
    )
    assert grade(load_task(PACK / "t1_canvas_card"), bordered) == Verdict("pass", "")

    transitioned = tmp_path / "transitioned"
    shutil.copytree(FIXTURES / "good_static", transitioned)
    with (transitioned / "styles.css").open("a") as styles:
        styles.write("canvas { transition: visibility 1s; }")
    assert grade(load_task(PACK / "t1_canvas_card"), transitioned) == Verdict("pass", "")

    low_contrast = tmp_path / "low-contrast"
    shutil.copytree(FIXTURES / "good_static", low_contrast)
    (low_contrast / "styles.css").write_text(
        "html,body{margin:0;background:#000}canvas{display:block;width:800px;height:600px}"
    )
    (low_contrast / "app.js").write_text(
        "const ctx=document.querySelector('canvas').getContext('2d');"
        "ctx.fillStyle='#000';ctx.fillRect(0,0,800,600);"
        "ctx.fillStyle='#0c0c0c';ctx.fillRect(400,0,400,600);"
    )
    assert grade(load_task(PACK / "t1_canvas_card"), low_contrast) == Verdict("pass", "")


def test_spinning_page_times_out_and_leaves_no_grader_processes(tmp_path, monkeypatch):
    workspace = tmp_path / "spinning"
    workspace.mkdir()
    (workspace / "index.html").write_text(
        '<!doctype html><canvas></canvas><script src="/app.js"></script>'
    )
    (workspace / "styles.css").write_text("canvas { width: 100px; height: 100px; }")
    (workspace / "app.js").write_text("while (true) {}")

    process_groups = []
    original_popen = subprocess.Popen

    def capture_worker(*args, **kwargs):
        command = args[0]
        if "--worker" in command:
            process = original_popen(*args, **kwargs)
            process_groups.append(process.pid)
            return process
        return original_popen(*args, **kwargs)

    started = time.monotonic()
    with monkeypatch.context() as patcher:
        patcher.setattr(grader_support.subprocess, "Popen", capture_worker)
        result = grader_support.grade(workspace, require_input=False, timeout_s=4)
    elapsed = time.monotonic() - started

    assert result["status"] == "fail"
    assert result["failure_reason"] == "grader_timeout"
    assert result["details"] == ["grader_timeout"]
    assert len(process_groups) == 1
    assert elapsed < 5.5

    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            os.killpg(process_groups[0], 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        os.killpg(process_groups[0], signal.SIGKILL)
        pytest.fail("grader process group survived its timeout")
