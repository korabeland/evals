"""Inspect a local HTML page in headless Chromium and report browser signals."""

from __future__ import annotations

import json
import sys
import base64
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1"}


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass


def inspect(path: Path) -> dict:
    page_path = path.resolve()
    if not page_path.is_file():
        raise FileNotFoundError(f"HTML page not found: {page_path}")

    errors: list[str] = []
    outside_requests: list[str] = []
    handler = partial(QuietHandler, directory=str(page_path.parent))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True, args=["--disable-background-networking"]
            )
            try:
                page = browser.new_page()
                page.add_init_script(
                    """(() => {
                      const contexts = new WeakMap();
                      const original = HTMLCanvasElement.prototype.getContext;
                      HTMLCanvasElement.prototype.getContext = function(type, ...options) {
                        const normalizedType = String(type).toLowerCase();
                        if (normalizedType.startsWith('webgl')) {
                          options[0] = {...(options[0] || {}), preserveDrawingBuffer: true};
                        }
                        const context = original.call(this, type, ...options);
                        if (context) contexts.set(this, normalizedType);
                        return context;
                      };
                      window.__pageCheckCanvasContexts = contexts;
                    })();"""
                )
                page.on("console", lambda message: errors.append(message.text)
                        if message.type == "error" else None)
                page.on("pageerror", lambda error: errors.append(str(error)))

                def guard_request(route):
                    request_url = route.request.url
                    parsed = urlsplit(request_url)
                    if parsed.hostname not in LOCAL_HOSTS:
                        outside_requests.append(request_url)
                        route.abort()
                    else:
                        route.continue_()

                page.route("**/*", guard_request)
                url = f"http://127.0.0.1:{server.server_port}/{page_path.name}"
                page.goto(url, wait_until="load", timeout=15000)
                canvases = page.locator("canvas").evaluate_all(
                    "items => items.map(canvas => {"
                    "const width = canvas.width, height = canvas.height;"
                    "if (!width || !height) return {width, height, drawn_pixels: 0, non_blank: false};"
                    "try {"
                    "const recorded = window.__pageCheckCanvasContexts.get(canvas);"
                    "const context = recorded ? canvas.getContext(recorded) : canvas.getContext('2d');"
                    "let pixels;"
                    "if (context && (!recorded || recorded === '2d')) {"
                    "pixels = context.getImageData(0, 0, width, height).data;"
                    "} else {"
                    "const gl = canvas.getContext('webgl2') || canvas.getContext('webgl') || canvas.getContext('experimental-webgl');"
                    "if (!gl) return {width, height, drawn_pixels: 0, non_blank: false};"
                    "gl.finish();"
                    "pixels = new Uint8Array(width * height * 4);"
                    "gl.readPixels(0, 0, width, height, gl.RGBA, gl.UNSIGNED_BYTE, pixels);"
                    "let drawn_pixels = 0;"
                    "for (let i = 3; i < pixels.length; i += 4) if (pixels[i] !== 0) drawn_pixels++;"
                    "return {width, height, drawn_pixels, non_blank: drawn_pixels > 0, webgl: true};"
                    "}"
                    "let drawn_pixels = 0;"
                    "for (let i = 3; i < pixels.length; i += 4)"
                    "if (pixels[i] !== 0) drawn_pixels++;"
                    "return {width, height, drawn_pixels, non_blank: drawn_pixels > 0};"
                    "} catch (error) {"
                    "return {width, height, drawn_pixels: 0, non_blank: false, read_error: String(error)};"
                    "}"
                    "})"
                )
                canvas_elements = page.locator("canvas")
                for index, canvas_report in enumerate(canvases):
                    if not canvas_report.pop("webgl", False) or canvas_report["drawn_pixels"]:
                        continue
                    png = base64.b64encode(canvas_elements.nth(index).screenshot()).decode("ascii")
                    visible_pixels = page.evaluate(
                        "async encoded => {"
                        "const image = new Image();"
                        "image.src = 'data:image/png;base64,' + encoded;"
                        "await image.decode();"
                        "const sample = document.createElement('canvas');"
                        "sample.width = image.width; sample.height = image.height;"
                        "const context = sample.getContext('2d');"
                        "context.drawImage(image, 0, 0);"
                        "const pixels = context.getImageData(0, 0, image.width, image.height).data;"
                        "const first = [pixels[0], pixels[1], pixels[2]];"
                        "let different = 0;"
                        "for (let i = 0; i < pixels.length; i += 4)"
                        "if (pixels[i] !== first[0] || pixels[i+1] !== first[1] || pixels[i+2] !== first[2]) different++;"
                        "return different;"
                        "}",
                        png,
                    )
                    canvas_report["drawn_pixels"] = visible_pixels
                    canvas_report["non_blank"] = visible_pixels > 0
                return {
                    "page": str(page_path),
                    "canvases": canvases,
                    "console_errors": errors,
                    "outside_requests": outside_requests,
                }
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("index.html")
    try:
        report = inspect(path)
    except Exception as error:
        print(json.dumps({"error": str(error)}))
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
