"""Headless browser checks shared by the web-build task graders."""

from __future__ import annotations

import json
import os
import shutil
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
    configured = os.environ.get("WEB_BUILD_CHROME")
    candidates = (
        configured,
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
    )
    executable = next((p for p in candidates if p and Path(p).is_file()), None)
    options = {"headless": True, "args": ["--disable-background-networking"]}
    if executable:
        options["executable_path"] = executable
    return playwright.chromium.launch(**options)


def grade(workspace: str | Path, *, require_input: bool) -> dict:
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
    input_changed = None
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

            try:
                page.goto(url, wait_until="load", timeout=7000)
            except PlaywrightError:
                errors.append("page.load")
            page.wait_for_timeout(700)
            before = page.evaluate(_PIXEL_SAMPLE)
            variance = before.get("variance", 0) if before else 0
            if not before or not before.get("ok") or variance < 20 or before.get("visible", 0) < 20:
                errors.append("blank_canvas")

            if require_input:
                canvas = page.locator("canvas").first
                try:
                    box = canvas.bounding_box(timeout=1000)
                except PlaywrightError:
                    box = None
                if box:
                    page.wait_for_timeout(160)
                    idle = page.evaluate(_PIXEL_SAMPLE)
                    natural_change = _changed_fraction(before, idle)
                    x = box["x"] + box["width"] / 2
                    y = box["y"] + box["height"] / 2
                    page.mouse.move(x, y)
                    page.mouse.down()
                    page.mouse.move(x + box["width"] * 0.24, y + box["height"] * 0.15, steps=3)
                    page.mouse.up()
                    page.wait_for_timeout(160)
                    after = page.evaluate(_PIXEL_SAMPLE)
                    input_changed = _changed_fraction(idle, after)
                    if input_changed < max(0.02, natural_change * 1.5 + 0.005):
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
    return {
        "status": "fail" if failures else "pass",
        "failure_reason": failures[0] if failures else "",
        "details": failures,
        "canvas_variance": variance,
        "input_changed_fraction": input_changed,
        "remote_requests": remote_requests,
    }


_PIXEL_SAMPLE = """() => {
  const canvas = document.querySelector('canvas');
  if (!canvas || !canvas.width || !canvas.height) return {ok:false,pixels:[]};
  let ctx;
  try { ctx = canvas.getContext('2d', {willReadFrequently:true}); } catch (_) {}
  if (!ctx) return {ok:false,pixels:[]};
  const image = ctx.getImageData(0, 0, canvas.width, canvas.height);
  const pixels = [];
  let total = 0, totalSq = 0, count = 0, visible = 0;
  const step = Math.max(1, Math.floor(Math.sqrt(canvas.width * canvas.height / 12000)));
  for (let y=0; y<canvas.height; y+=step) for (let x=0; x<canvas.width; x+=step) {
    const i=(y*canvas.width+x)*4;
    const lum=Math.round((image.data[i]+image.data[i+1]+image.data[i+2])/3);
    pixels.push(lum); total+=lum; totalSq+=lum*lum; count++;
    if (image.data[i+3]>0 && lum>8) visible++;
  }
  const mean=total/Math.max(1,count);
  return {ok:true,variance:totalSq/Math.max(1,count)-mean*mean,visible,pixels};
}"""


def _changed_fraction(before: dict, after: dict) -> float:
    if not before or not after or not before.get("ok") or not after.get("ok"):
        return 0.0
    if len(before["pixels"]) != len(after["pixels"]):
        return 0.0
    changed = sum(abs(a - b) > 12 for a, b in zip(before["pixels"], after["pixels"]))
    return changed / max(1, len(before["pixels"]))


if __name__ == "__main__":
    print(json.dumps(grade(sys.argv[1], require_input=sys.argv[2] == "1")))
