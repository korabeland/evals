"""Inspect a local HTML page in headless Chromium and report browser signals."""

from __future__ import annotations

import json
import base64
import os
import stat
import socketserver
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1"}
PAGE_ASSETS = {"/index.html", "/styles.css", "/app.js"}


def read_page_asset(path: str) -> bytes:
    if path not in PAGE_ASSETS:
        raise FileNotFoundError(path)
    name = path[1:]
    try:
        descriptor = os.open(name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        raise FileNotFoundError(path) from error
    with os.fdopen(descriptor, "rb") as asset:
        if not stat.S_ISREG(os.fstat(asset.fileno()).st_mode):
            raise FileNotFoundError(path)
        return asset.read()


class PageHandler(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass

    def do_GET(self):
        self.serve_asset(include_body=True)

    def do_HEAD(self):
        self.serve_asset(include_body=False)

    def serve_asset(self, include_body: bool):
        path = urlsplit(self.path).path
        try:
            contents = read_page_asset(path)
        except OSError:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        content_type = {
            "/index.html": "text/html; charset=utf-8",
            "/styles.css": "text/css; charset=utf-8",
            "/app.js": "text/javascript; charset=utf-8",
        }[path]
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(contents)))
        self.end_headers()
        if include_body:
            self.wfile.write(contents)


class OutsideBlocker:
    def __init__(self):
        owner = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    first = self.rfile.readline(8192).decode("latin1").strip()
                    method, target, *_ = first.split(" ", 2)
                    headers = {}
                    while True:
                        line = self.rfile.readline(8192)
                        if not line or line in (b"\r\n", b"\n"):
                            break
                        key, _, value = line.decode("latin1").partition(":")
                        headers[key.lower()] = value.strip()
                    if method.upper() == "CONNECT":
                        host = urlsplit("//" + target).hostname or target.split(":", 1)[0]
                        owner.remote_websockets.append(f"wss://{host}")
                    else:
                        parsed = urlsplit(target)
                        is_websocket = parsed.scheme in {"ws", "wss"} or headers.get("upgrade", "").lower() == "websocket"
                        if is_websocket:
                            host = parsed.hostname or headers.get("host", "").split(":", 1)[0]
                            path = parsed.path or "/"
                            owner.remote_websockets.append(f"{parsed.scheme or 'ws'}://{host}{path}")
                        else:
                            owner.remote_requests.append(target)
                    self.wfile.write(
                        b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                    )
                except (OSError, ValueError):
                    pass

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.remote_requests = []
        self.remote_websockets = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def config(self):
        port = self.server.server_address[1]
        return {"server": f"http://127.0.0.1:{port}", "bypass": "127.0.0.1,localhost,::1"}

    def start(self):
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def inspect() -> dict:
    try:
        read_page_asset("/index.html")
    except FileNotFoundError as error:
        raise FileNotFoundError("HTML page not found: index.html") from error

    errors: list[str] = []
    outside_requests: list[str] = []
    outside_blocker = OutsideBlocker()
    outside_blocker.start()
    server = ThreadingHTTPServer(("127.0.0.1", 0), PageHandler)
    server.daemon_threads = True
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(
                    headless=True, args=["--disable-background-networking"]
                )
            except Exception as error:
                raise RuntimeError(f"Chromium launch failed: {error}") from error
            try:
                context = browser.new_context(
                    viewport={"width": 800, "height": 600},
                    service_workers="block",
                    proxy=outside_blocker.config,
                )

                def guard_request(route):
                    request_url = route.request.url
                    parsed = urlsplit(request_url)
                    if parsed.hostname not in LOCAL_HOSTS:
                        outside_requests.append(request_url)
                        route.abort()
                    else:
                        route.continue_()

                context.route("**/*", guard_request)
                page = context.new_page()
                page.on("console", lambda message: errors.append(message.text)
                        if message.type == "error" else None)
                page.on("pageerror", lambda error: errors.append(str(error)))
                url = f"http://127.0.0.1:{server.server_port}/index.html"
                page.goto(url, wait_until="load", timeout=15000)
                page.wait_for_timeout(1000)
                canvas_meta = page.locator("canvas").evaluate_all(
                    "items => items.map(canvas => {"
                    "const width = canvas.width, height = canvas.height;"
                    "const context = canvas.getContext('2d');"
                    "const rect = canvas.getBoundingClientRect();"
                    "return {width, height, two_d: Boolean(context), rect: {"
                    "left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom}};"
                    "})"
                )
                before = base64.b64encode(
                    page.screenshot(animations="disabled", caret="hide")
                ).decode("ascii")
                canvases = []
                for index, meta in enumerate(canvas_meta):
                    pixels = 0
                    if meta["two_d"] and meta["width"] and meta["height"]:
                        canvas = page.locator("canvas").nth(index)
                        canvas.evaluate(
                            "element => { const context = element.getContext('2d');"
                            "element.__pageCheckSnapshot = context.getImageData(0, 0, element.width, element.height);"
                            "context.clearRect(0, 0, element.width, element.height); }"
                        )
                        try:
                            after = base64.b64encode(
                                page.screenshot(animations="disabled", caret="hide")
                            ).decode("ascii")
                        finally:
                            canvas.evaluate(
                                "element => { const context = element.getContext('2d');"
                                "context.putImageData(element.__pageCheckSnapshot, 0, 0);"
                                "delete element.__pageCheckSnapshot; }"
                            )
                        pixels = page.evaluate(
                            "async ([beforeData, afterData, rect]) => {"
                            "const decode = data => new Promise((resolve, reject) => {"
                            "const image = new Image(); image.onload = () => resolve(image);"
                            "image.onerror = reject; image.src = 'data:image/png;base64,' + data; });"
                            "const [before, after] = await Promise.all([decode(beforeData), decode(afterData)]);"
                            "const sample = document.createElement('canvas');"
                            "sample.width = before.width; sample.height = before.height;"
                            "const context = sample.getContext('2d', {willReadFrequently: true});"
                            "context.drawImage(before, 0, 0); const first = context.getImageData(0, 0, sample.width, sample.height).data;"
                            "context.clearRect(0, 0, sample.width, sample.height); context.drawImage(after, 0, 0);"
                            "const second = context.getImageData(0, 0, sample.width, sample.height).data;"
                            "const left = Math.max(0, Math.floor(rect.left)), top = Math.max(0, Math.floor(rect.top));"
                            "const right = Math.min(sample.width, Math.ceil(rect.right)), bottom = Math.min(sample.height, Math.ceil(rect.bottom));"
                            "let changed = 0; for (let y = top; y < bottom; y++) for (let x = left; x < right; x++) {"
                            "const i = (y * sample.width + x) * 4;"
                            "if (first[i] !== second[i] || first[i+1] !== second[i+1] ||"
                            "first[i+2] !== second[i+2] || first[i+3] !== second[i+3]) changed++; }"
                            "return changed; }",
                            [before, after, meta["rect"]],
                        )
                    canvases.append({
                        "width": meta["width"],
                        "height": meta["height"],
                        "drawn_pixels": pixels,
                        "non_blank": pixels > 0,
                    })
                return {
                    "page": "index.html",
                    "canvases": canvases,
                    "console_errors": errors,
                    "outside_requests": (
                        outside_requests
                        + outside_blocker.remote_requests
                        + outside_blocker.remote_websockets
                    ),
                }
            finally:
                context.close()
                browser.close()
    finally:
        outside_blocker.close()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)


def main() -> int:
    try:
        if len(sys.argv) != 1:
            raise ValueError("page-check reads index.html from the task folder")
        report = inspect()
    except Exception as error:
        message = str(error)
        print(json.dumps({"error": message}))
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
