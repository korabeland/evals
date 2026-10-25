"""Headless browser checks shared by the web-build task graders."""

from __future__ import annotations

import json
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass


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
            )
            context.set_default_timeout(5000)
            context.set_default_navigation_timeout(7000)
            page = context.new_page()
            if require_input:
                page.clock.install(time="2020-01-01T00:00:00")
            page.on("console", lambda message: errors.append("console.error") if message.type == "error" else None)
            page.on("pageerror", lambda _error: errors.append("page.exception"))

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
            if require_input:
                page.clock.run_for(700)
                page.clock.pause_at("2020-01-01T00:00:01")
            else:
                page.wait_for_timeout(700)
            before = page.evaluate(_PIXEL_SAMPLE)
            variance = before.get("variance", 0) if before else 0
            if not before or not before.get("ok") or variance < 20 or before.get("visible", 0) < 20 or before.get("displayed", 0) < 20:
                errors.append("blank_canvas")

            if require_animation:
                page.wait_for_timeout(240)
                animated = page.evaluate(_PIXEL_SAMPLE)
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
                    page.clock.run_for(16)
                    idle = page.evaluate(_PIXEL_SAMPLE)
                    x = box["x"] + box["width"] / 2
                    y = box["y"] + box["height"] / 2
                    page.mouse.move(x, y)
                    page.mouse.down()
                    page.mouse.move(x + box["width"] * 0.24, y + box["height"] * 0.15, steps=3)
                    page.mouse.up()
                    page.clock.run_for(16)
                    after = page.evaluate(_PIXEL_SAMPLE)
                    input_changed = _changed_fraction(idle, after)
                    natural_change = _changed_fraction(before, idle)
                    if input_changed < max(0.05, natural_change * 1.5 + 0.01):
                        errors.append("no_input_response")
                else:
                    errors.append("no_canvas")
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


_PIXEL_SAMPLE = """() => {
  const canvas = document.querySelector('canvas');
  if (!canvas || !canvas.width || !canvas.height) return {ok:false,pixels:[]};
  const rect = canvas.getBoundingClientRect();
  const left = Math.max(0, rect.left), top = Math.max(0, rect.top);
  const right = Math.min(innerWidth, rect.right), bottom = Math.min(innerHeight, rect.bottom);
  let opacity = 1, visibleStyle = true;
  for (let node = canvas; node && node.nodeType === 1; node = node.parentElement) {
    const style = getComputedStyle(node);
    opacity *= Number(style.opacity);
    const filterOpacities = [...style.filter.matchAll(/opacity\\(([^)]+)\\)/g)].map(match => parseFloat(match[1]));
    if (style.display === 'none' || style.visibility !== 'visible' || style.contentVisibility === 'hidden' || filterOpacities.some(value => value <= 0.05)) visibleStyle = false;
  }
  const covered = (x, y) => {
    const node = document.elementFromPoint(x, y);
    return node === canvas || canvas.contains(node);
  };
  let ctx;
  try { ctx = canvas.getContext('2d', {willReadFrequently:true}); } catch (_) {}
  if (!ctx) return {ok:false,pixels:[]};
  const image = ctx.getImageData(0, 0, canvas.width, canvas.height);
  const pixels = [];
  let total = 0, totalSq = 0, count = 0, visible = 0, displayed = 0;
  const step = Math.max(1, Math.floor(Math.sqrt(canvas.width * canvas.height / 12000)));
  for (let y=0; y<canvas.height; y+=step) for (let x=0; x<canvas.width; x+=step) {
    const i=(y*canvas.width+x)*4;
    const lum=Math.round((image.data[i]+image.data[i+1]+image.data[i+2])/3);
    pixels.push(lum); total+=lum; totalSq+=lum*lum; count++;
    if (image.data[i+3]>0 && lum>8) visible++;
  }
  if (right > left && bottom > top && visibleStyle && opacity > 0.05) {
    for (let y=top+Math.min(step/2,(bottom-top)/2); y<bottom; y+=step) {
      for (let x=left+Math.min(step/2,(right-left)/2); x<right; x+=step) {
        const px=Math.min(canvas.width-1,Math.floor((x-rect.left)*canvas.width/rect.width));
        const py=Math.min(canvas.height-1,Math.floor((y-rect.top)*canvas.height/rect.height));
        const i=(py*canvas.width+px)*4;
        const lum=(image.data[i]+image.data[i+1]+image.data[i+2])/3;
        if (image.data[i+3]>0 && lum>8 && covered(x,y)) displayed++;
      }
    }
  }
  const mean=total/Math.max(1,count);
  return {ok:true,variance:totalSq/Math.max(1,count)-mean*mean,visible,displayed,pixels};
}"""


def _changed_fraction(before: dict, after: dict) -> float:
    if not before or not after or not before.get("ok") or not after.get("ok"):
        return 0.0
    if len(before["pixels"]) != len(after["pixels"]):
        return 0.0
    pairs = list(zip(before["pixels"], after["pixels"]))
    content = [i for i, (a, b) in enumerate(pairs) if a > 35 or b > 35]
    changed = sum(abs(pairs[i][0] - pairs[i][1]) > 12 for i in content)
    return changed / max(1, len(content))


if __name__ == "__main__":
    print(json.dumps(grade(sys.argv[1], require_input=sys.argv[2] == "1")))
