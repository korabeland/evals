"""End-to-end checks for the deterministic headless browser grader."""

import json
import os
import signal
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
    # An outer limit at or under the browser limit would cut a slow page off early and leave
    # Chromium running, because the browser worker has its own process group.
    for task in runner._load_pack_tasks(pack, None):
        assert task.timeout_s > grader_support.GRADER_TIMEOUT_SECONDS, task.id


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


def test_slow_pulse_passes_while_the_same_scene_held_still_fails(tmp_path):
    # Every probe stays within the 20-unit bar from startup, but two later samples differ enough.
    # The twin page draws the same scene with the pulse switched off, so the only difference
    # between the two verdicts is the pulse.
    pulsing = tmp_path / "pulsing"
    shutil.copytree(FIXTURES / "good_slow_pulse", pulsing)
    pulsing_verdict = grade(load_task(PACK / "t2_animated_orbit"), pulsing)
    assert pulsing_verdict == Verdict("pass", ""), pulsing_verdict

    held = tmp_path / "held"
    shutil.copytree(FIXTURES / "good_held_scene", held)

    verdict = grade(load_task(PACK / "t2_animated_orbit"), held)

    assert verdict.status == "fail"
    grader_output = json.loads((held / "grader_stdout.txt").read_text().splitlines()[-1])
    assert grader_output["details"] == ["animation_not_observed"]
    assert grader_output["animation_changed_fraction"] < 0.05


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


def test_css_background_does_not_count_as_canvas_drawing(tmp_path):
    workspace = tmp_path / "css-background-only"
    workspace.mkdir()
    (workspace / "index.html").write_text(
        '<!doctype html><html><head><link rel="stylesheet" href="/styles.css"></head>'
        '<body><canvas width="800" height="600"></canvas>'
        '<script src="/app.js"></script>'
        '</body></html>'
    )
    (workspace / "styles.css").write_text(
        "html,body{margin:0}canvas{display:block;width:800px;height:600px;"
        "background:repeating-linear-gradient(90deg,#000 0 6px,#fff 6px 12px)}"
    )
    (workspace / "app.js").write_text(
        "document.querySelector('canvas').animate([{opacity:.35},{opacity:.85}],"
        "{duration:1000,iterations:Infinity});"
    )

    verdict = grade(load_task(PACK / "t1_canvas_card"), workspace)

    assert verdict.status == "fail"
    grader_output = json.loads((workspace / "grader_stdout.txt").read_text().splitlines()[-1])
    assert "blank_canvas" in grader_output["details"]


def test_paused_invisible_animation_does_not_count_as_canvas_drawing(tmp_path):
    workspace = tmp_path / "paused-animation"
    shutil.copytree(FIXTURES / "good_static", workspace)
    (workspace / "styles.css").write_text(
        "html,body{margin:0;background:black}canvas{display:block;width:800px;height:600px}"
    )
    (workspace / "app.js").write_text(
        "const canvas=document.querySelector('canvas'),ctx=canvas.getContext('2d');"
        "ctx.fillStyle='white';ctx.fillRect(250,200,300,200);"
        "const animation=canvas.animate([{opacity:0},{opacity:1}],{duration:500,fill:'forwards'});"
        "animation.pause();animation.currentTime=0;"
    )

    verdict = grade(load_task(PACK / "t1_canvas_card"), workspace)

    assert verdict.status == "fail"
    grader_output = json.loads((workspace / "grader_stdout.txt").read_text().splitlines()[-1])
    assert "blank_canvas" in grader_output["details"]


def test_smooth_canvas_gradient_counts_as_visible_content(tmp_path):
    workspace = tmp_path / "smooth-gradient"
    shutil.copytree(FIXTURES / "good_static", workspace)
    (workspace / "app.js").write_text(
        "const ctx=document.querySelector('canvas').getContext('2d');"
        "const gradient=ctx.createLinearGradient(0,0,800,0);"
        "gradient.addColorStop(0,'black');gradient.addColorStop(1,'#646464');"
        "ctx.fillStyle=gradient;ctx.fillRect(0,0,800,600);"
    )

    assert grade(load_task(PACK / "t1_canvas_card"), workspace) == Verdict("pass", "")


def test_unhandled_waapi_pulse_does_not_count_as_mouse_response(tmp_path):
    workspace = tmp_path / "waapi-pulse"
    workspace.mkdir()
    (workspace / "styles.css").write_text(
        "html,body{margin:0}canvas{display:block;width:800px;height:600px}"
    )
    (workspace / "index.html").write_text(
        '<!doctype html><html><body><canvas width="800" height="600"></canvas>'
        '<script src="/app.js"></script></body></html>'
    )
    (workspace / "app.js").write_text(
        "const canvas=document.querySelector('canvas'),ctx=canvas.getContext('2d');"
        "ctx.fillStyle='white';ctx.fillRect(250,200,300,200);"
        "canvas.animate([{opacity:.7},{opacity:1}],{duration:640,iterations:Infinity});"
    )

    verdict = grade(load_task(PACK / "t3_mouse_orbit"), workspace)

    assert verdict.status == "fail"
    grader_output = json.loads((workspace / "grader_stdout.txt").read_text().splitlines()[-1])
    assert "no_input_response" in grader_output["details"]
    assert grader_output["input_changed_fraction"] == 0


def test_moving_glyphs_are_not_diluted_by_smooth_canvas_background(tmp_path):
    workspace = tmp_path / "glyph-response"
    workspace.mkdir()
    (workspace / "styles.css").write_text(
        "html,body{margin:0}canvas{display:block;width:800px;height:600px}"
    )
    (workspace / "index.html").write_text(
        '<!doctype html><html><head><style>html,body{margin:0}canvas{display:block}</style></head>'
        '<body><canvas width="800" height="600"></canvas><script src="/app.js"></script></body></html>'
    )
    (workspace / "app.js").write_text(
        "const canvas=document.querySelector('canvas'),ctx=canvas.getContext('2d');"
        "const gradient=ctx.createLinearGradient(0,0,800,0);gradient.addColorStop(0,'black');"
        "gradient.addColorStop(1,'#646464');let offset=0,dragging=false;"
        "function draw(){ctx.fillStyle=gradient;ctx.fillRect(0,0,800,600);"
        "ctx.fillStyle='white';for(let y=0;y<10;y++)for(let x=0;x<10;x++)"
        "ctx.fillRect(12+x*18+offset,12+y*18,6,6);requestAnimationFrame(draw)}draw();"
        "canvas.addEventListener('pointerdown',()=>dragging=true);"
        "canvas.addEventListener('pointermove',()=>{if(dragging)offset=300});"
        "canvas.addEventListener('pointerup',()=>dragging=false);"
    )

    assert grade(load_task(PACK / "t3_mouse_orbit"), workspace) == Verdict("pass", "")


@pytest.mark.parametrize("rewind", [False, True])
def test_application_animation_pause_and_rewind_survive_input_sampling(tmp_path, rewind):
    workspace = tmp_path / "animation-rewind"
    workspace.mkdir()
    (workspace / "styles.css").write_text(
        "html,body{margin:0}canvas{display:block;width:800px;height:600px}"
    )
    (workspace / "index.html").write_text(
        '<!doctype html><html><head><style>html,body{margin:0}canvas{display:block}</style></head>'
        '<body><div id="wrapper"><canvas width="800" height="600"></canvas></div>'
        '<script src="/app.js"></script></body></html>'
    )
    script = (
        "const canvas=document.querySelector('canvas'),wrapper=document.querySelector('#wrapper');"
        "const ctx=canvas.getContext('2d');let offset=0,dragging=false,animation;"
        "function draw(){ctx.fillStyle='#888';ctx.fillRect(0,0,800,600);ctx.fillStyle='white';"
        "for(let y=0;y<10;y++)for(let x=0;x<10;x++)ctx.fillRect(12+x*18+offset,12+y*18,6,6);"
        "requestAnimationFrame(draw)}draw();"
        # The animation runs in real time until the grader first looks, so its length is far beyond
        # any machine's delay. The grader must sample the input response where it held the animation
        # before the drag, so the hiding point is just past the position the page finds at pointerdown.
        "setTimeout(()=>{animation=wrapper.animate([{opacity:1},{opacity:1}],"
        "{duration:600000,fill:'forwards'});animation.currentTime=100000},700);"
        "canvas.addEventListener('pointerdown',()=>{dragging=true;if(animation){"
        "const edge=(animation.currentTime+500)/600000;animation.pause();"
        + ("animation.currentTime=0;" if rewind else "")
        + "animation.effect.setKeyframes([{opacity:1,offset:0},{opacity:1,offset:edge},"
        "{opacity:0,offset:edge},{opacity:0,offset:1}]);}});"
        "canvas.addEventListener('pointermove',()=>{if(dragging)offset=300});"
        "canvas.addEventListener('pointerup',()=>dragging=false);"
    )
    (workspace / "app.js").write_text(script)

    assert grade(load_task(PACK / "t3_mouse_orbit"), workspace) == Verdict("pass", "")


def test_canvas_inline_background_survives_repeated_samples(tmp_path):
    workspace = tmp_path / "inline-background"
    workspace.mkdir()
    (workspace / "index.html").write_text(
        '<!doctype html><html><head><link rel="stylesheet" href="/styles.css"></head>'
        '<body><canvas style="background-color:black" width="800" height="600"></canvas>'
        '<script src="/app.js"></script></body></html>'
    )
    (workspace / "styles.css").write_text(
        "html,body{margin:0;background:white}canvas{display:block;width:800px;height:600px}"
    )
    (workspace / "app.js").write_text(
        "const canvas=document.querySelector('canvas'),ctx=canvas.getContext('2d');let t=0;"
        "function draw(){ctx.clearRect(0,0,800,600);ctx.fillStyle='white';"
        "ctx.fillRect(80+Math.sin(t)*40,180,260,240);t+=.08;requestAnimationFrame(draw)}draw();"
    )

    assert grade(load_task(PACK / "t2_animated_orbit"), workspace) == Verdict("pass", "")


def test_spinning_page_times_out_and_leaves_no_grader_processes(tmp_path, monkeypatch):
    workspace = tmp_path / "spinning"
    workspace.mkdir()
    timeout_s = 8
    script_started = threading.Event()

    class StartedHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            script_started.set()
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

        def log_message(self, _format, *_args):
            pass

    marker_server = ThreadingHTTPServer(("127.0.0.1", 0), StartedHandler)
    marker_server.daemon_threads = True
    marker_thread = threading.Thread(target=marker_server.serve_forever, daemon=True)
    marker_thread.start()
    marker_url = f"http://127.0.0.1:{marker_server.server_port}/started"
    (workspace / "index.html").write_text(
        '<!doctype html><canvas></canvas><script src="/app.js"></script>'
    )
    (workspace / "styles.css").write_text("canvas { width: 100px; height: 100px; }")
    (workspace / "app.js").write_text(
        f"const marker=new XMLHttpRequest();marker.open('GET','{marker_url}',false);"
        "marker.send();while(true){}"
    )

    grader_processes = []
    observed_descendants = []
    original_popen = subprocess.Popen

    def capture_grader(*args, **kwargs):
        command = args[0]
        if "--worker" in command:
            process = original_popen(*args, **kwargs)
            grader_processes.append(process)
            return process
        return original_popen(*args, **kwargs)

    outcome = {}

    def run_grade():
        outcome["result"] = grader_support.grade(
            workspace,
            require_input=False,
            timeout_s=timeout_s,
        )

    started = time.monotonic()
    grade_thread = threading.Thread(target=run_grade)
    try:
        with monkeypatch.context() as patcher:
            patcher.setattr(grader_support.subprocess, "Popen", capture_grader)
            grade_thread.start()
            assert script_started.wait(timeout_s - 2), "the page script did not start before timeout"
            assert len(grader_processes) == 1
            observed_descendants = grader_support._process_descendants(grader_processes[0].pid)
            commands = [process["command"].lower() for process in observed_descendants]
            assert any("chrom" in command for command in commands)
            assert any(process["pgid"] != grader_processes[0].pid for process in observed_descendants)
            grade_thread.join(timeout_s + 2)
        assert not grade_thread.is_alive()
        elapsed = time.monotonic() - started

        result = outcome["result"]
        assert result["status"] == "fail"
        assert result["failure_reason"] == "grader_timeout"
        assert result["details"] == ["grader_timeout"]
        assert elapsed < timeout_s + 2

        exited_pids = {process["pid"] for process in grader_support._process_snapshot()}
        assert grader_processes[0].pid not in exited_pids
        assert not ({process["pid"] for process in observed_descendants} & exited_pids)
    finally:
        if grader_processes:
            worker = grader_processes[0]
            current_descendants = grader_support._process_descendants(worker.pid)
            all_descendants = {
                process["pid"]: process
                for process in observed_descendants + current_descendants
            }
            grader_support._terminate_processes(list(all_descendants.values()))
            try:
                os.killpg(worker.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                try:
                    os.kill(worker.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            worker.wait()
            grader_support._wait_for_processes(all_descendants)
        grade_thread.join(timeout_s + 7)
        marker_server.shutdown()
        marker_server.server_close()
        marker_thread.join(timeout=2)


def _small_region_page(workspace: Path, animated: bool) -> Path:
    """A busy static scene plus a small patch that pulses (or sits still when not animated)."""
    shutil.copytree(FIXTURES / "good_static", workspace)
    pulse = (
        "let t=0;function tick(){ctx.fillStyle=t%2?'#ffffff':'#101725';"
        "ctx.fillRect(50,50,55,55);t++;requestAnimationFrame(tick)}tick();"
        if animated
        else "ctx.fillStyle='#ffffff';ctx.fillRect(50,50,55,55);"
    )
    with (workspace / "app.js").open("a") as script:
        script.write("\n" + pulse)
    return workspace


def test_animation_bar_is_a_parameter_and_defaults_to_five_percent(tmp_path):
    small = _small_region_page(tmp_path / "small", animated=True)

    default_bar = grader_support.grade(small, require_input=False, require_animation=True)
    v4_bar = grader_support.grade(
        small, require_input=False, require_animation=True, animation_min_fraction=0.01
    )

    fraction = v4_bar["animation_changed_fraction"]
    assert 0.01 <= fraction < 0.05, fraction
    assert v4_bar["status"] == "pass", v4_bar
    assert default_bar["status"] == "fail"
    assert "animation_not_observed" in default_bar["details"]


def test_static_page_fails_the_lowered_animation_bar(tmp_path):
    static = _small_region_page(tmp_path / "static", animated=False)

    verdict = grader_support.grade(
        static, require_input=False, require_animation=True, animation_min_fraction=0.01
    )

    assert verdict["status"] == "fail"
    assert verdict["animation_changed_fraction"] < 0.01
    assert "animation_not_observed" in verdict["details"]


def test_v4_grade_scripts_pass_the_one_percent_bar(monkeypatch):
    import runpy
    import sys
    import types

    seen = {}
    fake = types.ModuleType("web_build.grader_support")
    fake.PLAYGROUND_GRADER_TIMEOUT_SECONDS = grader_support.PLAYGROUND_GRADER_TIMEOUT_SECONDS
    fake.grade = lambda workspace, **kwargs: seen.setdefault(kwargs["require_animation"], kwargs) or {}
    monkeypatch.setitem(sys.modules, "web_build.grader_support", fake)
    monkeypatch.setattr(sys, "argv", ["grade.py", "unused"])

    v4_scripts = sorted((ROOT / "tasks" / "playground_build_v4").glob("*/grade.py"))
    assert len(v4_scripts) == 9
    for script in v4_scripts:
        seen.clear()
        runpy.run_path(str(script), run_name="__main__")
        assert seen[True]["animation_min_fraction"] == 0.01, script


def _eased_drag_page(workspace: Path, *, responds: bool) -> Path:
    """An animated scene whose drag response eases in over many frames (or ignores drag)."""
    workspace.mkdir()
    (workspace / "index.html").write_text(
        '<!doctype html><html><head><link rel="stylesheet" href="/styles.css"></head>'
        '<body><canvas width="800" height="600"></canvas><script src="/app.js"></script></body></html>'
    )
    (workspace / "styles.css").write_text(
        "html,body{margin:0;background:#091a2b}canvas{display:block;width:800px;height:600px}"
    )
    drag_handler = (
        "let dragging=false;"
        "canvas.addEventListener('pointerdown',()=>{dragging=true});"
        "canvas.addEventListener('pointermove',()=>{if(dragging)targetWind=1});"
        "canvas.addEventListener('pointerup',()=>{dragging=false});"
        if responds
        else ""
    )
    (workspace / "app.js").write_text(
        "const canvas=document.querySelector('canvas'),ctx=canvas.getContext('2d');"
        "let t=0,targetWind=0,wind=0,speed=0,offset=0;"
        + drag_handler
        + "function frame(){"
        "t+=0.025;"
        "wind+=(targetWind-wind)*0.03;"
        "speed+=(wind-speed)*0.03;"
        "offset+=speed*4;"
        "ctx.fillStyle='#091a2b';ctx.fillRect(0,0,800,600);"
        "ctx.strokeStyle='#2c5d7c';ctx.lineWidth=2;"
        "for(let row=0;row<10;row++){"
        "const y=70+row*52+Math.sin(t*2+row)*3;"
        "ctx.beginPath();ctx.moveTo(80,y);ctx.lineTo(720,y);ctx.stroke();"
        "}"
        "ctx.fillStyle='#f4cc62';"
        "ctx.fillRect(220+offset,210,160,180);"
        "ctx.fillStyle='#54dcff';"
        "ctx.fillRect(250+offset,240,100,120);"
        "requestAnimationFrame(frame);"
        "}"
        "requestAnimationFrame(frame);"
    )
    return workspace


def test_eased_drag_response_passes_after_settle_wait_and_would_fail_at_160ms(tmp_path, monkeypatch):
    eased = _eased_drag_page(tmp_path / "eased", responds=True)
    unresponsive = _eased_drag_page(tmp_path / "unresponsive", responds=False)

    with monkeypatch.context() as patcher:
        patcher.setattr(grader_support, "INPUT_SETTLE_WAIT_MS", 160)
        short_wait = grader_support._grade_in_browser(eased, require_input=True)

    settled = grader_support.grade(eased, require_input=True)
    ignored = grader_support.grade(unresponsive, require_input=True)

    assert short_wait["status"] == "fail", short_wait
    assert "no_input_response" in short_wait["details"]
    assert short_wait["input_changed_fraction"] < 0.05

    assert settled["status"] == "pass", settled
    assert settled["input_changed_fraction"] >= 0.05

    assert ignored["status"] == "fail", ignored
    assert "no_input_response" in ignored["details"]
    assert ignored["input_changed_fraction"] == 0


@pytest.mark.parametrize(
    ("fixture", "detail"),
    [
        ("broken_missing_canvas", "blank_canvas"),
        ("broken_disappearing_canvas", "animation_not_observed"),
    ],
)
def test_animation_sampling_skips_missing_canvas_frames(tmp_path, fixture, detail):
    workspace = tmp_path / "workspace"
    shutil.copytree(FIXTURES / fixture, workspace)

    verdict = grade(load_task(PACK / "t2_animated_orbit"), workspace)

    assert verdict.status == "fail"
    grader_output = json.loads((workspace / "grader_stdout.txt").read_text().splitlines()[-1])
    assert detail in grader_output["details"]
