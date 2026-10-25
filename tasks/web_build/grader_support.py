"""Headless browser checks shared by the web-build task graders."""

from __future__ import annotations

import base64
import json
import socketserver
import threading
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


def _browser(playwright):
    return playwright.chromium.launch(headless=True, args=["--disable-background-networking"])


def grade(workspace: str | Path, *, require_input: bool, require_animation: bool = False) -> dict:
    ws = Path(workspace).resolve()
    expected = ("index.html", "styles.css", "app.js")
    missing = [name for name in expected if not (ws / name).is_file()]
    if missing:
        return {"status": "fail", "failure_reason": "no_artifact", "details": missing}

    handler = lambda *args, **kwargs: QuietHandler(*args, directory=str(ws), **kwargs)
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
    animation_changed = None
    variance = 0.0
    browser = None
    context = None
    try:
        with sync_playwright() as playwright:
            browser = _browser(playwright)
            context = browser.new_context(
                viewport={"width": 800, "height": 600},
                service_workers="block",
                proxy=proxy.config,
            )
            context.set_default_timeout(5000)
            context.set_default_navigation_timeout(7000)
            page = context.new_page()
            sample_page = context.new_page()
            page.clock.install(time="2020-01-01T00:00:00")
            pause_time = page.evaluate("() => new Date(Date.now() + 1000).toISOString()")
            page.clock.pause_at(pause_time)
            if require_input:
                context.add_init_script("""let seed=123456789; Math.random=()=>{seed=(seed*1664525+1013904223)>>>0;return seed/4294967296}""")
            control_page = context.new_page() if require_input else None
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
                    websocket.close(code=1008, reason="Remote WebSockets are blocked")

            context.route_web_socket("**/*", local_websocket_only)

            try:
                page.goto(url, wait_until="load", timeout=7000)
            except PlaywrightError:
                errors.append("page.load")
            if control_page:
                try:
                    control_page.goto(url, wait_until="load", timeout=7000)
                except PlaywrightError:
                    errors.append("page.load")
            _advance_clock(page, 700, errors)
            before = _sample(page, sample_page)
            variance = before.get("variance", 0) if before else 0
            if not before or not before.get("ok") or variance < 20 or len(_foreground_mask(before)) < 20 or _displayed_content(before) < 20:
                errors.append("blank_canvas")

            if require_animation:
                _advance_clock(page, 240, errors)
                animated = _sample(page, sample_page)
                animation_changed = _changed_fraction(before, animated)
                if animation_changed < 0.05:
                    errors.append("animation_not_observed")

            if require_input:
                canvas = page.locator("canvas").first
                try:
                    box = canvas.bounding_box(timeout=1000)
                except PlaywrightError:
                    box = None
                if box:
                    control_before = _sample(control_page, sample_page)
                    x = box["x"] + box["width"] / 2
                    y = box["y"] + box["height"] / 2
                    page.mouse.move(x, y)
                    page.mouse.down()
                    page.mouse.move(x + box["width"] * 0.24, y + box["height"] * 0.15, steps=3)
                    _advance_clock(page, 160, errors)
                    page.mouse.up()
                    _advance_clock(page, 160, errors)
                    after = _sample(page, sample_page)
                    control_after = _sample(control_page, sample_page)
                    input_changed = _input_response_fraction(before, after, control_before, control_after)
                    if input_changed < 0.05:
                        errors.append("no_input_response")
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
        if browser:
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
    return {
        "status": "fail" if failures else "pass",
        "failure_reason": failures[0] if failures else "",
        "details": failures,
        "canvas_variance": variance,
        "input_changed_fraction": input_changed,
        "animation_changed_fraction": animation_changed,
        "remote_requests": remote_requests,
        "remote_websockets": remote_websockets,
    }


def _advance_clock(page, duration: int, errors: list[str]):
    try:
        page.clock.run_for(duration)
    except PlaywrightError:
        if "page.exception" not in errors:
            errors.append("page.exception")


def _sample(page, sample_page):
    animation_time = page.evaluate("() => Date.now() - Date.parse('2020-01-01T00:00:00Z')")
    page.evaluate(_SYNC_CSS_ANIMATIONS, animation_time)
    sample = page.evaluate(_BITMAP_SAMPLE)
    if not sample or not sample.get("ok"):
        return sample
    screenshot = base64.b64encode(page.screenshot(timeout=5000)).decode("ascii")
    positions = sample.pop("positions")
    viewport = sample.pop("viewport")
    sample["displayedPixels"] = sample_page.evaluate(
        _SCREEN_SAMPLE,
        {"screenshot": screenshot, "positions": positions, "viewport": viewport},
    )
    channels = [channel for color in sample["displayedPixels"] if color is not None for channel in color]
    mean = sum(channels) / max(1, len(channels))
    sample["variance"] = sum((channel - mean) ** 2 for channel in channels) / max(1, len(channels))
    return sample


_SYNC_CSS_ANIMATIONS = """time => {
  for (const animation of document.getAnimations()) {
    if (animation instanceof CSSAnimation || animation instanceof CSSTransition) {
      animation.pause();
      animation.currentTime = time;
    }
  }
}"""


_BITMAP_SAMPLE = """() => {
  const canvas = document.querySelector('canvas');
  if (!canvas || !canvas.width || !canvas.height) return {ok:false,pixels:[]};
  const rect = canvas.getBoundingClientRect();
  const style = getComputedStyle(canvas);
  const borderLeft = parseFloat(style.borderLeftWidth), borderRight = parseFloat(style.borderRightWidth);
  const borderTop = parseFloat(style.borderTopWidth), borderBottom = parseFloat(style.borderBottomWidth);
  const paddingLeft = parseFloat(style.paddingLeft), paddingRight = parseFloat(style.paddingRight);
  const paddingTop = parseFloat(style.paddingTop), paddingBottom = parseFloat(style.paddingBottom);
  const borderWidth = canvas.offsetWidth || rect.width || 1;
  const borderHeight = canvas.offsetHeight || rect.height || 1;
  const contentWidth = borderWidth - borderLeft - borderRight - paddingLeft - paddingRight;
  const contentHeight = borderHeight - borderTop - borderBottom - paddingTop - paddingBottom;
  const [originX, originY, originZ=0] = style.transformOrigin.split(/\s+/).map(parseFloat);
  const matrix = style.transform === 'none' ? new DOMMatrix() : new DOMMatrix(style.transform);
  const transformPoint = (x, y) => {
    const point = matrix.transformPoint(new DOMPoint(x-originX,y-originY,-originZ));
    const w = point.w || 1;
    return [originX + point.x/w, originY + point.y/w];
  };
  const corners = [[0,0],[borderWidth,0],[0,borderHeight],[borderWidth,borderHeight]].map(([x,y]) => transformPoint(x,y));
  const transformedLeft = Math.min(...corners.map(point => point[0]));
  const transformedTop = Math.min(...corners.map(point => point[1]));
  const layoutLeft = rect.left - transformedLeft;
  const layoutTop = rect.top - transformedTop;
  let compositingOpacity = 1;
  for (let node = canvas; node && node.nodeType === 1; node = node.parentElement) {
    const nodeStyle = getComputedStyle(node);
    compositingOpacity *= Number(nodeStyle.opacity);
    const filters = [...nodeStyle.filter.matchAll(/opacity\(([^)]+)\)/g)];
    for (const filter of filters) compositingOpacity *= Math.max(0, Math.min(1, parseFloat(filter[1])));
  }
  let ctx;
  try { ctx = canvas.getContext('2d', {willReadFrequently:true}); } catch (_) {}
  if (!ctx) return {ok:false,pixels:[]};
  const bitmap = ctx.getImageData(0, 0, canvas.width, canvas.height);
  const pixels = [], positions = [];
  const step = Math.max(1, Math.floor(Math.sqrt(canvas.width * canvas.height / 12000)));
  for (let y=0; y<canvas.height; y+=step) for (let x=0; x<canvas.width; x+=step) {
    const i=(y*canvas.width+x)*4;
    pixels.push([bitmap.data[i],bitmap.data[i+1],bitmap.data[i+2],bitmap.data[i+3]]);
    const localX = borderLeft + paddingLeft + (x+0.5)*contentWidth/canvas.width;
    const localY = borderTop + paddingTop + (y+0.5)*contentHeight/canvas.height;
    const transformed = transformPoint(localX, localY);
    positions.push([layoutLeft+transformed[0],layoutTop+transformed[1]]);
  }
  return {ok:true,pixels,positions,viewport:[innerWidth,innerHeight],compositingOpacity,columns:Math.ceil(canvas.width/step),rows:Math.ceil(canvas.height/step)};
}"""


_SCREEN_SAMPLE = """async ({screenshot, positions, viewport}) => {
  const image = new Image();
  image.src = `data:image/png;base64,${screenshot}`;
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
}"""


def _changed_fraction(before: dict, after: dict) -> float:
    if not before or not after or not before.get("ok") or not after.get("ok"):
        return 0.0
    if _displayed_content(before) < 20 or _displayed_content(after) < 20:
        return 0.0
    if len(before["pixels"]) != len(after["pixels"]):
        return 0.0
    mask = _visible_foreground_mask(before) | _visible_foreground_mask(after)
    mask = {i for i in mask if before["displayedPixels"][i] is not None and after["displayedPixels"][i] is not None}
    changed = sum(_color_distance(before["displayedPixels"][i], after["displayedPixels"][i]) > 20 for i in mask)
    return changed / max(1, len(mask))


def _input_response_fraction(before: dict, after: dict, control_before: dict, control_after: dict) -> float:
    samples = (before, after, control_before, control_after)
    if any(not sample or not sample.get("ok") for sample in samples):
        return 0.0
    if any(_displayed_content(sample) < 20 for sample in samples):
        return 0.0
    if any(len(sample["pixels"]) != len(before["pixels"]) for sample in samples):
        return 0.0
    mask = set().union(*(_visible_foreground_mask(sample) for sample in samples))
    mask = {i for i in mask if all(sample["displayedPixels"][i] is not None for sample in samples)}
    changed = 0
    for i in mask:
        input_delta = [after["displayedPixels"][i][c] - before["displayedPixels"][i][c] for c in range(3)]
        control_delta = [control_after["displayedPixels"][i][c] - control_before["displayedPixels"][i][c] for c in range(3)]
        if _color_distance(input_delta, control_delta) > 24:
            changed += 1
    return changed / max(1, len(mask))


def _foreground_mask(sample: dict) -> set[int]:
    pixels = sample["pixels"]
    columns, rows = sample["columns"], sample["rows"]
    foreground = set()
    for index, color in enumerate(pixels):
        if len(color) > 3 and color[3] <= 16:
            continue
        x, y = index % columns, index // columns
        neighbors = []
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                nx, ny = x + dx, y + dy
                if (dx or dy) and 0 <= nx < columns and 0 <= ny < rows:
                    neighbors.append(pixels[ny * columns + nx])
        if neighbors and max(_color_distance(color, neighbor) for neighbor in neighbors) >= 22:
            foreground.add(index)
    return foreground


def _color_distance(left, right) -> float:
    return sum((a - b) ** 2 for a, b in zip(left, right)) ** 0.5


def _displayed_content(sample: dict) -> int:
    return len(_visible_foreground_mask(sample))


def _visible_foreground_mask(sample: dict) -> set[int]:
    mask = _foreground_mask(sample)
    displayed = sample["displayedPixels"]
    visible = set()
    for i in mask:
        shown = displayed[i]
        if shown is None:
            continue
        neighbors = list(_neighbors(i, sample))
        shown_neighbors = [displayed[n] for n in neighbors if displayed[n] is not None]
        shown_contrast = max((_color_distance(shown, neighbor) for neighbor in shown_neighbors), default=0)
        if _composited_pixel_matches(sample, i, shown, neighbors) and shown_contrast >= 8:
            visible.add(i)
    return visible


def _composited_pixel_matches(sample: dict, index: int, shown, neighbors) -> bool:
    rgba = sample["pixels"][index]
    opacity = sample.get("compositingOpacity", 1)
    alpha = (rgba[3] / 255 if len(rgba) > 3 else 1) * opacity
    if alpha >= 0.98:
        return _color_distance(rgba[:3], shown) < 24
    displayed = sample["displayedPixels"]
    backgrounds = [
        (sample["pixels"][neighbor], displayed[neighbor])
        for neighbor in neighbors
        if displayed[neighbor] is not None
        and _color_distance(rgba[:3], sample["pixels"][neighbor][:3]) >= 22
    ]
    if not backgrounds:
        return True
    inferred_backgrounds = []
    for neighbor, rendered in backgrounds:
        neighbor_alpha = (neighbor[3] / 255 if len(neighbor) > 3 else 1) * opacity
        if neighbor_alpha < 0.98:
            inferred_backgrounds.append([
                (rendered[channel] - neighbor[channel] * neighbor_alpha) / max(0.02, 1 - neighbor_alpha)
                for channel in range(3)
            ])
    if not inferred_backgrounds:
        return True
    background = [sum(color[channel] for color in inferred_backgrounds) / len(inferred_backgrounds) for channel in range(3)]
    composited = [rgba[channel] * alpha + background[channel] * (1 - alpha) for channel in range(3)]
    return _color_distance(composited, shown) < 24


def _neighbors(index: int, sample: dict):
    columns, rows = sample["columns"], sample["rows"]
    x, y = index % columns, index // columns
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            nx, ny = x + dx, y + dy
            if (dx or dy) and 0 <= nx < columns and 0 <= ny < rows:
                yield ny * columns + nx
