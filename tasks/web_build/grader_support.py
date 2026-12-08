"""Headless browser checks shared by the web-build task graders."""

from __future__ import annotations

import base64
import json
import os
import signal
import socketserver
import subprocess
import sys
import threading
import time
from contextlib import nullcontext
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass


class _BlockRemoteProxy:
    def __init__(self):
        owner = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.settimeout(1)
                stream = self.request.makefile("rb")
                try:
                    first = stream.readline(8192).decode("latin1").strip()
                    method, target, *_ = first.split(" ", 2)
                    headers = {}
                    while True:
                        line = stream.readline(8192)
                        if not line or line in (b"\r\n", b"\n"):
                            break
                        key, _, value = line.decode("latin1").partition(":")
                        headers[key.lower()] = value.strip()
                    if method.upper() == "CONNECT":
                        host = urlsplit("//" + target).hostname or target.split(":", 1)[0]
                        owner.remote_websockets.append(f"wss://{host}")
                        owner.websocket_event.set()
                    else:
                        parsed = urlsplit(target)
                        is_websocket = parsed.scheme in {"ws", "wss"} or headers.get("upgrade", "").lower() == "websocket"
                        if is_websocket:
                            host = parsed.hostname or headers.get("host", "").split(":", 1)[0]
                            path = parsed.path or "/"
                            owner.remote_websockets.append(f"{parsed.scheme or 'ws'}://{host}{path}")
                            owner.websocket_event.set()
                        else:
                            owner.remote_requests.append(target)
                    self.request.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                except (OSError, ValueError):
                    pass
                finally:
                    stream.close()

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.server.timeout = 1
        self.remote_requests: list[str] = []
        self.remote_websockets: list[str] = []
        self.websocket_event = threading.Event()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def config(self):
        port = self.server.server_address[1]
        return {"server": f"http://127.0.0.1:{port}", "bypass": "127.0.0.1,localhost,::1"}

    def start(self):
        self.thread.start()

    def wait_for_websocket(self, timeout: float):
        self.websocket_event.wait(timeout)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


GRADER_TIMEOUT_SECONDS = 30
# Share of drawn pixels that must change during the animation check. web-build keeps 5%;
# playground-build-v4 passes 1% because its prompts allow a small animated region.
DEFAULT_ANIMATION_MIN_FRACTION = 0.05
# The animation check samples the page every ANIMATION_STEP_MS after startup, up to
# ANIMATION_SAMPLES times, and passes when any pair of sampled frames clears the bar.
# A slow glow pulse with a period of about 3 s can change too little by 240 ms to clear the
# 20-unit colour bar, and it can return to its starting colour at some later instant, so one
# startup comparison is not enough. Several samples across about 1.2 s cover both cases.
ANIMATION_STEP_MS = 240
ANIMATION_SAMPLES = 5
# Virtual time after mouse release before sampling the measured input response,
# giving eased multi-frame changes time to become visible.
INPUT_SETTLE_WAIT_MS = 1000
CLOCK_ORIGIN = "2020-01-01T00:00:00Z"


def _browser(playwright):
    return playwright.chromium.launch(headless=True, args=["--disable-background-networking"])


def _process_snapshot():
    result = subprocess.run(
        ["ps", "-axo", "pid=,ppid=,pgid=,command="],
        capture_output=True,
        text=True,
        check=True,
        timeout=2,
    )
    processes = []
    for line in result.stdout.splitlines():
        fields = line.strip().split(None, 3)
        if len(fields) == 4:
            pid, parent_pid, group_id = map(int, fields[:3])
            processes.append({"pid": pid, "ppid": parent_pid, "pgid": group_id, "command": fields[3]})
    return processes


def _process_descendants(root_pid: int, processes=None):
    processes = _process_snapshot() if processes is None else processes
    children = {}
    for process in processes:
        children.setdefault(process["ppid"], []).append(process)
    descendants = []
    pending = [root_pid]
    while pending:
        parent_pid = pending.pop(0)
        for child in children.get(parent_pid, []):
            descendants.append(child)
            pending.append(child["pid"])
    return descendants


def _terminate_processes(processes):
    unique = {process["pid"]: process for process in processes}
    groups = {process["pgid"] for process in unique.values() if process["pgid"] != os.getpgrp()}
    for group_id in groups:
        try:
            os.killpg(group_id, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    for process in reversed(list(unique.values())):
        try:
            os.kill(process["pid"], signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    return sorted(unique)


def _wait_for_processes(process_ids, timeout=5):
    remaining = set(process_ids)
    deadline = time.monotonic() + timeout
    while remaining and time.monotonic() < deadline:
        present = {process["pid"] for process in _process_snapshot()}
        remaining.intersection_update(present)
        if remaining:
            time.sleep(0.05)
    return sorted(remaining)


def _stop_process_tree(worker):
    descendants = _process_descendants(worker.pid)
    process_ids = _terminate_processes(descendants)
    try:
        os.killpg(worker.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            os.kill(worker.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    worker.communicate()
    return _wait_for_processes(process_ids)


def grade(
    workspace: str | Path,
    *,
    require_input: bool,
    require_animation: bool = False,
    animation_min_fraction: float = DEFAULT_ANIMATION_MIN_FRACTION,
    input_steps: int = 1,
    timeout_s: float = GRADER_TIMEOUT_SECONDS,
    check_after_input: bool = False,
    startup_wait_ms: int = 700,
) -> dict:
    ws = Path(workspace).resolve()
    expected = ("index.html", "styles.css", "app.js")
    missing = [name for name in expected if not (ws / name).is_file()]
    if missing:
        return {"status": "fail", "failure_reason": "no_artifact", "details": missing}

    worker = subprocess.Popen(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--worker",
            str(ws),
            "1" if require_input else "0",
            "1" if require_animation else "0",
            str(input_steps),
            repr(float(animation_min_fraction)),
            "1" if check_after_input else "0",
            str(startup_wait_ms),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = worker.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        remaining = _stop_process_tree(worker)
        return {
            "status": "fail",
            "failure_reason": "grader_timeout",
            "details": ["grader_timeout"] + (["process_cleanup_incomplete"] if remaining else []),
        }
    if worker.returncode != 0:
        return {
            "status": "error",
            "failure_reason": "browser_grader_crash",
            "details": stderr[-2000:] or f"grader worker exited {worker.returncode}",
        }
    for line in reversed(stdout.splitlines()):
        try:
            result = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(result, dict) and result.get("status") in {"pass", "fail", "error"}:
            return result
    return {
        "status": "error",
        "failure_reason": "browser_grader_crash",
        "details": stderr[-2000:] or "grader worker returned no verdict",
    }


def _grade_in_browser(
    workspace: str | Path,
    *,
    require_input: bool,
    require_animation: bool = False,
    animation_min_fraction: float = DEFAULT_ANIMATION_MIN_FRACTION,
    input_steps: int = 1,
    browser=None,
    check_after_input: bool = False,
    startup_wait_ms: int = 700,
) -> dict:
    ws = Path(workspace).resolve()
    def handler(*args, **kwargs):
        return QuietHandler(*args, directory=str(ws), **kwargs)

    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/index.html"
    proxy = _BlockRemoteProxy()
    proxy.start()
    errors: list[str] = []
    remote_requests: list[str] = []
    remote_websockets: list[str] = []
    input_changed = None
    input_step_fractions = []
    animation_changed = None
    variance = 0.0
    after_input_diagnostics = None
    owns_browser = browser is None
    context = None
    try:
        with (sync_playwright() if owns_browser else nullcontext()) as playwright:
            if owns_browser:
                browser = _browser(playwright)
            context = browser.new_context(
                viewport={"width": 800, "height": 600},
                service_workers="block",
                proxy=proxy.config,
            )
            context.set_default_timeout(5000)
            context.set_default_navigation_timeout(7000)
            context.add_init_script(_TRACK_ANIMATION_COMMANDS)
            page = context.new_page()
            sample_page = context.new_page()
            page.clock.install(time=CLOCK_ORIGIN)
            pause_time = page.evaluate("() => new Date(Date.now() + 1000).toISOString()")
            page.clock.pause_at(pause_time)
            control_page = context.new_page() if require_input else None
            if require_input:
                context.add_init_script("""let seed=123456789; Math.random=()=>{seed=(seed*1664525+1013904223)>>>0;return seed/4294967296}""")
            workers_created = []
            page.on("worker", lambda _worker: workers_created.append(True))
            if control_page:
                control_page.on("worker", lambda _worker: workers_created.append(True))

            def observe(candidate_page):
                candidate_page.on("console", lambda message: errors.append("console.error") if message.type == "error" else None)
                candidate_page.on("pageerror", lambda _error: errors.append("page.exception"))

            observe(page)
            if control_page:
                observe(control_page)

            def local_only(route):
                request_url = route.request.url
                host = urlsplit(request_url).hostname or ""
                if host in {"127.0.0.1", "localhost", "::1"}:
                    route.continue_()
                else:
                    remote_requests.append(request_url)
                    route.abort()

            context.route("**/*", local_only)

            def local_websocket_only(websocket):
                request_url = websocket.url
                host = urlsplit(request_url).hostname or ""
                if host in {"127.0.0.1", "localhost", "::1"}:
                    websocket.connect_to_server()
                else:
                    remote_websockets.append(request_url)

            context.route_web_socket(lambda _request_url: True, local_websocket_only)

            try:
                page.goto(url, wait_until="load", timeout=7000)
            except PlaywrightError:
                errors.append("page.load")
            if control_page:
                try:
                    control_page.goto(url, wait_until="load", timeout=7000)
                except PlaywrightError:
                    errors.append("page.load")
            _advance_clock(page, startup_wait_ms, errors)
            before = _sample(page, sample_page)
            variance = before.get("variance", 0) if before else 0
            if not before or not before.get("ok") or variance < 20 or _displayed_content(before) < 20:
                _advance_clock(page, 100, errors)
                before = _sample(page, sample_page)
                variance = before.get("variance", 0) if before else 0
                if not before or not before.get("ok") or variance < 20 or _displayed_content(before) < 20:
                    errors.append("blank_canvas")

            if require_animation:
                animation_changed = 0.0
                earlier_frames = [
                    (
                        before,
                        _visible_foreground_mask(before, include_broad_contrast=False),
                        _displayed_content(before),
                    )
                ]
                for _ in range(ANIMATION_SAMPLES):
                    _advance_clock(page, ANIMATION_STEP_MS, errors)
                    animated = _sample(page, sample_page)
                    animated_mask = _visible_foreground_mask(animated, include_broad_contrast=False)
                    animated_content = _displayed_content(animated)
                    animation_changed = max(
                        (
                            animation_changed,
                            *(
                                _changed_fraction(earlier, animated, earlier_mask, animated_mask, earlier_content, animated_content)
                                for earlier, earlier_mask, earlier_content in earlier_frames
                            ),
                        )
                    )
                    if animation_changed >= animation_min_fraction:
                        break
                    earlier_frames.append((animated, animated_mask, animated_content))
                if animation_changed < animation_min_fraction:
                    errors.append("animation_not_observed")

            if require_input:
                canvas = page.locator("canvas").first
                try:
                    box = canvas.bounding_box(timeout=1000)
                except PlaywrightError:
                    box = None
                if box:
                    step_threshold = 0.05 if input_steps == 1 else 0.03
                    drag_width = 0.24 if input_steps == 1 else 0.45
                    drag_height = 0.15 if input_steps == 1 else 0.3

                    def canvas_box(target):
                        try:
                            return target.locator("canvas").first.bounding_box(timeout=1000)
                        except PlaywrightError:
                            return None

                    def begin_gesture(target, step):
                        current_box = canvas_box(target)
                        if not current_box:
                            return False
                        x = current_box["x"] + current_box["width"] / 2
                        y = current_box["y"] + current_box["height"] / 2
                        offset_x = drag_width if step % 2 == 0 else -drag_width
                        offset_y = drag_height if step < 2 else -drag_height
                        target.mouse.move(x, y)
                        target.mouse.down()
                        target.mouse.move(
                            x + current_box["width"] * offset_x,
                            y + current_box["height"] * offset_y,
                            steps=3,
                        )
                        return True

                    for step in range(input_steps):
                        if input_steps > 1:
                            try:
                                page.goto(url, wait_until="load", timeout=7000)
                                control_page.goto(url, wait_until="load", timeout=7000)
                            except PlaywrightError:
                                errors.append("page.load")
                            _advance_clock(page, startup_wait_ms, errors)
                            for previous_step in range(step):
                                begin_gesture(page, previous_step)
                                begin_gesture(control_page, previous_step)
                                _advance_clock(page, 160, errors)
                                page.mouse.up()
                                control_page.mouse.up()
                                _advance_clock(page, 160, errors)
                        if input_steps == 1:
                            reference_animations = before.get("animationStates", []) if before else []
                            step_before = before
                        else:
                            step_before = _sample(page, sample_page)
                            reference_animations = step_before.get("animationStates", [])
                        control_before = _sample(control_page, sample_page, reference_animations)
                        if not begin_gesture(page, step):
                            errors.append("no_canvas")
                            continue
                        _advance_clock(page, 160, errors)
                        page.mouse.up()
                        _advance_clock(page, INPUT_SETTLE_WAIT_MS, errors)
                        after = _sample(page, sample_page, reference_animations)
                        control_after = _sample(control_page, sample_page, reference_animations)
                        response = _input_response_fraction(step_before, after, control_before, control_after)
                        input_step_fractions.append(response)
                        if response < step_threshold:
                            failure = "no_input_response" if input_steps == 1 else f"no_input_response_step_{step + 1}"
                            errors.append(failure)
                    input_changed = input_step_fractions[0] if input_step_fractions else 0.0
                    if check_after_input:
                        _advance_clock(page, 500, errors)
                        final = _sample(page, sample_page)
                        after_input_diagnostics = {
                            "fixture_state": page.evaluate("() => window.__breaksAfterUse ?? null"),
                            "sample": {
                                "variance": final.get("variance", 0) if final else 0,
                                "displayed_content_count": _displayed_content(final) if final else 0,
                                "canvas_color_count": _canvas_color_count(final),
                            },
                        }
                        if not final or not final.get("ok") or _canvas_color_count(final) < 2:
                            errors.append("blank_after_input")
                else:
                    errors.append("no_canvas")
            if workers_created:
                proxy.wait_for_websocket(0.5)
    except PlaywrightError as error:
        return {"status": "error", "failure_reason": "browser_grader_crash", "details": str(error)[-2000:]}
    finally:
        if context:
            try:
                context.close()
            except PlaywrightError:
                pass
        if browser and owns_browser:
            try:
                browser.close()
            except PlaywrightError:
                pass
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        proxy.close()

    remote_requests.extend(proxy.remote_requests)
    remote_websockets.extend(proxy.remote_websockets)

    failures = list(dict.fromkeys(errors))
    if remote_requests:
        failures.append("remote_request")
    if remote_websockets:
        failures.append("remote_websocket")
    result = {
        "status": "fail" if failures else "pass",
        "failure_reason": failures[0] if failures else "",
        "details": failures,
        "canvas_variance": variance,
        "input_changed_fraction": input_changed,
        "input_step_fractions": input_step_fractions,
        "animation_changed_fraction": animation_changed,
        "remote_requests": remote_requests,
        "remote_websockets": remote_websockets,
    }
    if after_input_diagnostics is not None:
        result["after_input_diagnostics"] = after_input_diagnostics
    return result


def _advance_clock(page, duration: int, errors: list[str]):
    try:
        page.clock.run_for(duration)
    except PlaywrightError:
        if "page.exception" not in errors:
            errors.append("page.exception")


def _sample(page, sample_page, reference_animations=None):
    animation_time = page.evaluate("origin => Date.now() - Date.parse(origin)", CLOCK_ORIGIN)
    animation_sync = _SYNC_ANIMATIONS if reference_animations is None else _ALIGN_ANIMATIONS
    animation_sync_state = animation_time if reference_animations is None else reference_animations
    animation_states = page.evaluate(animation_sync, animation_sync_state)
    session = page.context.new_cdp_session(page)
    try:
        session.send("DOM.enable")
        document = session.send("DOM.getDocument")
        node = session.send("DOM.querySelector", {"nodeId": document["root"]["nodeId"], "selector": "canvas"})
        if not node.get("nodeId"):
            return {"ok": False}
        try:
            model = session.send("DOM.getBoxModel", {"nodeId": node["nodeId"]}).get("model", {})
        except PlaywrightError:
            return {"ok": False}
    finally:
        session.detach()
    quad = model.get("content", [])
    if len(quad) != 8:
        return {"ok": False}
    sample = page.evaluate(_BITMAP_SAMPLE, quad)
    if not sample or not sample.get("ok"):
        return sample
    screenshot = base64.b64encode(page.screenshot(timeout=5000)).decode("ascii")
    blank_canvas = page.evaluate_handle("""() => {
      const canvas = document.querySelector('canvas');
      if (!canvas || !canvas.parentNode) return null;
      const parent = canvas.parentNode;
      const blank = canvas.cloneNode(false);
      const presentation = getComputedStyle(canvas);
      for (let i=0; i<presentation.length; i++) {
        const property = presentation.item(i);
        blank.style.setProperty(property, presentation.getPropertyValue(property), 'important');
      }
      blank.style.setProperty('animation', 'none', 'important');
      blank.style.setProperty('transition', 'none', 'important');
      parent.replaceChild(blank, canvas);
      return {canvas, blank, parent};
    }""")
    try:
        baseline_screenshot = base64.b64encode(page.screenshot(timeout=5000)).decode("ascii")
    finally:
        page.evaluate("state => state.parent.replaceChild(state.canvas, state.blank)", blank_canvas)
        blank_canvas.dispose()
        page.evaluate(animation_sync, animation_sync_state)
    positions = sample.pop("positions")
    viewport = sample.pop("viewport")
    rendered = sample_page.evaluate(
        _SCREEN_SAMPLE,
        {"screenshot": screenshot, "baselineScreenshot": baseline_screenshot, "positions": positions, "viewport": viewport},
    )
    sample["displayedPixels"] = rendered["displayedPixels"]
    bitmap_alpha = sample.pop("bitmapAlpha")
    sample["animationStates"] = animation_states
    sample["canvasContribution"] = [
        alpha > 0 and shown is not None and baseline is not None and _color_distance(shown, baseline) > 2
        for alpha, shown, baseline in zip(bitmap_alpha, rendered["displayedPixels"], rendered["baselinePixels"])
    ]
    channels = [channel for color in sample["displayedPixels"] if color is not None for channel in color]
    mean = sum(channels) / max(1, len(channels))
    sample["variance"] = sum((channel - mean) ** 2 for channel in channels) / max(1, len(channels))
    return sample


_SYNC_ANIMATIONS = """time => {
  const key = Symbol.for('web-build-grader.animationStates');
  const states = window[key] || (window[key] = new WeakMap());
  const commandKey = Symbol.for('web-build-grader.animationCommands');
  const commands = window[commandKey];
  const suppressKey = Symbol.for('web-build-grader.suppressAnimationCommands');
  const snapshot = [];
  for (const animation of document.getAnimations()) {
    const currentTime = animation.currentTime;
    const rate = animation.playbackRate;
    const command = commands && commands.get(animation);
    if (commands) commands.delete(animation);
    let state = states.get(animation);
    if (!state) {
      if (animation.playState !== 'running' || currentTime === null) {
        snapshot.push({currentTime, playbackRate: rate});
        continue;
      }
      state = {time, currentTime, rate, appPaused: false};
      states.set(animation, state);
    } else if (command && command.pause && animation.playState !== 'running') {
      state = {time, currentTime: currentTime ?? state.currentTime, rate, appPaused: true};
      states.set(animation, state);
    } else if (state.appPaused && animation.playState !== 'running') {
      state = {time, currentTime: currentTime ?? state.currentTime, rate, appPaused: true};
      states.set(animation, state);
    } else if (state.appPaused || (command && command.seek) || rate !== state.rate || currentTime !== state.currentTime || animation.playState === 'running') {
      state = {time, currentTime: currentTime ?? state.currentTime, rate, appPaused: false};
      states.set(animation, state);
    } else {
      state.currentTime += (time - state.time) * rate;
      state.time = time;
    }
    window[suppressKey] = true;
    animation.pause();
    animation.currentTime = state.currentTime;
    window[suppressKey] = false;
    snapshot.push({currentTime: state.currentTime, playbackRate: rate});
  }
  return snapshot;
}"""

_TRACK_ANIMATION_COMMANDS = """(() => {
  const key = Symbol.for('web-build-grader.animationCommands');
  const suppressKey = Symbol.for('web-build-grader.suppressAnimationCommands');
  const commands = window[key] || (window[key] = new WeakMap());
  const record = (animation, command) => {
    if (!window[suppressKey]) commands.set(animation, {...commands.get(animation), [command]: true});
  };
  const pause = Animation.prototype.pause;
  Animation.prototype.pause = function(...args) {
    record(this, 'pause');
    return pause.apply(this, args);
  };
  const currentTime = Object.getOwnPropertyDescriptor(Animation.prototype, 'currentTime');
  if (currentTime && currentTime.configurable && currentTime.get && currentTime.set) {
    Object.defineProperty(Animation.prototype, 'currentTime', {
      configurable: currentTime.configurable,
      enumerable: currentTime.enumerable,
      get() { return currentTime.get.call(this); },
      set(value) {
        record(this, 'seek');
        return currentTime.set.call(this, value);
      }
    });
  }
})();"""

_ALIGN_ANIMATIONS = """reference => {
  const animations = document.getAnimations();
  for (let i=0; i<animations.length; i++) {
    const animation = animations[i];
    const state = reference[i];
    if (!state || state.currentTime === null) {
      if (animation.playState === 'running') {
        window[Symbol.for('web-build-grader.suppressAnimationCommands')] = true;
        animation.pause();
        window[Symbol.for('web-build-grader.suppressAnimationCommands')] = false;
      }
      continue;
    }
    window[Symbol.for('web-build-grader.suppressAnimationCommands')] = true;
    animation.pause();
    animation.currentTime = state.currentTime;
    window[Symbol.for('web-build-grader.suppressAnimationCommands')] = false;
  }
}"""


_BITMAP_SAMPLE = """quad => {
  const canvas = document.querySelector('canvas');
  if (!canvas || !canvas.width || !canvas.height) return {ok:false};
  const corners = [[0,0],[1,0],[1,1],[0,1]];
  const equations = [];
  for (let i=0; i<4; i++) {
    const [u,v] = corners[i], x = quad[i*2], y = quad[i*2+1];
    equations.push([u,v,1,0,0,0,-x*u,-x*v,x]);
    equations.push([0,0,0,u,v,1,-y*u,-y*v,y]);
  }
  for (let column=0; column<8; column++) {
    let pivot=column;
    for (let row=column+1; row<8; row++) if (Math.abs(equations[row][column])>Math.abs(equations[pivot][column])) pivot=row;
    [equations[column],equations[pivot]]=[equations[pivot],equations[column]];
    const divisor=equations[column][column];
    if (Math.abs(divisor)<1e-9) return {ok:false};
    for (let j=column; j<9; j++) equations[column][j]/=divisor;
    for (let row=0; row<8; row++) {
      if (row===column) continue;
      const factor=equations[row][column];
      for (let j=column; j<9; j++) equations[row][j]-=factor*equations[column][j];
    }
  }
  const [a,b,c,d,e,f,g,h]=equations.map(row=>row[8]);
  const mapPoint=(u,v)=>{
    const w=g*u+h*v+1;
    return [(a*u+b*v+c)/w,(d*u+e*v+f)/w];
  };
  let ctx;
  try { ctx = canvas.getContext('2d'); } catch (_) {}
  if (!ctx) return {ok:false};
  const positions = [];
  const bitmapAlpha = [];
  const bitmapPixels = [];
  const pixels = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
  const step = Math.max(1, Math.floor(Math.sqrt(canvas.width * canvas.height / 12000)));
  for (let y=0; y<canvas.height; y+=step) for (let x=0; x<canvas.width; x+=step) {
    positions.push(mapPoint((x+0.5)/canvas.width,(y+0.5)/canvas.height));
    const pixel = (y*canvas.width+x)*4;
    bitmapAlpha.push(pixels[pixel+3]);
    bitmapPixels.push([pixels[pixel],pixels[pixel+1],pixels[pixel+2],pixels[pixel+3]]);
  }
  return {ok:true,positions,bitmapAlpha,bitmapPixels,viewport:[innerWidth,innerHeight],columns:Math.ceil(canvas.width/step),rows:Math.ceil(canvas.height/step)};
}"""


_SCREEN_SAMPLE = """async ({screenshot, baselineScreenshot, positions, viewport}) => {
  const read = async encoded => {
    const image = new Image();
    image.src = `data:image/png;base64,${encoded}`;
    await image.decode();
    const rendered = document.createElement('canvas');
    rendered.width = image.width; rendered.height = image.height;
    const context = rendered.getContext('2d', {willReadFrequently:true});
    context.drawImage(image, 0, 0);
    const data = context.getImageData(0, 0, rendered.width, rendered.height).data;
    const scaleX = image.width / viewport[0], scaleY = image.height / viewport[1];
    return positions.map(([x,y]) => {
      const sx=Math.floor(x*scaleX), sy=Math.floor(y*scaleY);
      if (sx<0 || sy<0 || sx>=rendered.width || sy>=rendered.height) return null;
      const i=(sy*rendered.width+sx)*4;
      return [data[i],data[i+1],data[i+2]];
    });
  };
  return {displayedPixels: await read(screenshot), baselinePixels: await read(baselineScreenshot)};
}"""


def _changed_fraction(
    before: dict,
    after: dict,
    before_mask: set[int] | None = None,
    after_mask: set[int] | None = None,
    before_content: int | None = None,
    after_content: int | None = None,
) -> float:
    if not before or not after or not before.get("ok") or not after.get("ok"):
        return 0.0
    if (before_content if before_content is not None else _displayed_content(before)) < 20:
        return 0.0
    if (after_content if after_content is not None else _displayed_content(after)) < 20:
        return 0.0
    if len(before["displayedPixels"]) != len(after["displayedPixels"]):
        return 0.0
    before_mask = before_mask if before_mask is not None else _visible_foreground_mask(before, include_broad_contrast=False)
    after_mask = after_mask if after_mask is not None else _visible_foreground_mask(after, include_broad_contrast=False)
    mask = before_mask | after_mask
    mask = {i for i in mask if before["displayedPixels"][i] is not None and after["displayedPixels"][i] is not None}
    changed = sum(_color_distance(before["displayedPixels"][i], after["displayedPixels"][i]) > 20 for i in mask)
    return changed / max(1, len(mask))


def _input_response_fraction(before: dict, after: dict, control_before: dict, control_after: dict) -> float:
    samples = (before, after, control_before, control_after)
    if any(not sample or not sample.get("ok") for sample in samples):
        return 0.0
    if any(_displayed_content(sample) < 20 for sample in samples):
        return 0.0
    if any(len(sample["displayedPixels"]) != len(before["displayedPixels"]) for sample in samples):
        return 0.0
    if any(len(sample["bitmapPixels"]) != len(before["bitmapPixels"]) for sample in samples):
        return 0.0
    mask = set().union(*(_visible_foreground_mask(sample, include_broad_contrast=False) for sample in samples))
    mask = {i for i in mask if all(sample["displayedPixels"][i] is not None for sample in samples)}
    changed = 0
    for i in mask:
        input_delta = [after["bitmapPixels"][i][c] - before["bitmapPixels"][i][c] for c in range(4)]
        control_delta = [control_after["bitmapPixels"][i][c] - control_before["bitmapPixels"][i][c] for c in range(4)]
        if _color_distance(input_delta, control_delta) > 24:
            changed += 1
    return changed / max(1, len(mask))


def _color_distance(left, right) -> float:
    return sum((a - b) ** 2 for a, b in zip(left, right)) ** 0.5


def _displayed_content(sample: dict) -> int:
    return len(_visible_foreground_mask(sample))


def _canvas_color_count(sample: dict | None) -> int:
    if not sample or not sample.get("ok"):
        return 0
    return len({tuple(pixel) for pixel in sample.get("bitmapPixels", [])})


def _visible_foreground_mask(sample: dict, *, include_broad_contrast: bool = True) -> set[int]:
    displayed = sample["displayedPixels"]
    visible = set()
    contributes = sample["canvasContribution"]
    contributing_colors = [
        color for color, contributed in zip(displayed, contributes)
        if contributed and color is not None
    ]
    contrast_extremes = [
        extreme
        for channel in range(3)
        for extreme in (
            min(contributing_colors, key=lambda color: color[channel]),
            max(contributing_colors, key=lambda color: color[channel]),
        )
    ] if contributing_colors else []
    for i, shown in enumerate(displayed):
        if shown is None:
            continue
        neighbors = list(_neighbors(i, sample))
        shown_neighbors = [displayed[n] for n in neighbors if displayed[n] is not None]
        local_contrast = max((_color_distance(shown, neighbor) for neighbor in shown_neighbors), default=0)
        if include_broad_contrast:
            broad_contrast = max((_color_distance(shown, color) for color in contrast_extremes), default=0)
            shown_contrast = max(local_contrast, broad_contrast)
        else:
            shown_contrast = local_contrast
        local_variation = any(displayed[n] != shown for n in neighbors if displayed[n] is not None)
        if shown_contrast >= 8 and local_variation and any(contributes[n] for n in (i, *neighbors)):
            visible.add(i)
    return visible


def _neighbors(index: int, sample: dict):
    columns, rows = sample["columns"], sample["rows"]
    x, y = index % columns, index // columns
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            nx, ny = x + dx, y + dy
            if (dx or dy) and 0 <= nx < columns and 0 <= ny < rows:
                yield ny * columns + nx


if __name__ == "__main__" and len(sys.argv) in {5, 6, 7, 8, 9} and sys.argv[1] == "--worker":
    verdict = _grade_in_browser(
        sys.argv[2],
        require_input=sys.argv[3] == "1",
        require_animation=sys.argv[4] == "1",
        input_steps=int(sys.argv[5]) if len(sys.argv) > 5 else 1,
        animation_min_fraction=float(sys.argv[6]) if len(sys.argv) > 6 else DEFAULT_ANIMATION_MIN_FRACTION,
        check_after_input=len(sys.argv) > 7 and sys.argv[7] == "1",
        startup_wait_ms=int(sys.argv[8]) if len(sys.argv) > 8 else 700,
    )
    print(json.dumps(verdict))
