"""Inspect a local HTML page in headless Chromium and report browser signals."""

from __future__ import annotations

import json
import socketserver
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from playwright.sync_api import sync_playwright


LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1"}


class PageHandler(SimpleHTTPRequestHandler):
    denied_names = {"harness_stdout.txt", "harness_stderr.txt"}

    def log_message(self, _format, *_args):
        pass

    def translate_path(self, path):
        root = Path(self.directory).resolve()
        parts = [part for part in unquote(urlsplit(path).path).split("/") if part]
        if any(part.startswith(".") or part in self.denied_names for part in parts):
            return str(root / "__page_check_denied__")
        candidate = root.joinpath(*parts).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            return str(root / "__page_check_denied__")
        if not candidate.is_file():
            return str(root / "__page_check_denied__")
        return str(candidate)

    def list_directory(self, _path):
        self.send_error(404)
        return None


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
    page_path = (Path.cwd() / "index.html").resolve()
    if not page_path.is_file():
        raise FileNotFoundError(f"HTML page not found: {page_path}")

    errors: list[str] = []
    outside_requests: list[str] = []
    outside_blocker = OutsideBlocker()
    outside_blocker.start()
    handler = partial(PageHandler, directory=str(page_path.parent))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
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
                context = browser.new_context(service_workers="block", proxy=outside_blocker.config)

                def guard_request(route):
                    request_url = route.request.url
                    parsed = urlsplit(request_url)
                    if parsed.hostname not in LOCAL_HOSTS:
                        outside_requests.append(request_url)
                        route.abort()
                    else:
                        route.continue_()

                def guard_websocket(websocket):
                    websocket_url = websocket.url
                    parsed = urlsplit(websocket_url)
                    if parsed.hostname not in LOCAL_HOSTS:
                        outside_requests.append(websocket_url)
                    else:
                        websocket.connect_to_server()

                context.route("**/*", guard_request)
                context.route_web_socket("**/*", guard_websocket)
                page = context.new_page()
                page.on("console", lambda message: errors.append(message.text)
                        if message.type == "error" else None)
                page.on("pageerror", lambda error: errors.append(str(error)))
                url = f"http://127.0.0.1:{server.server_port}/{page_path.name}"
                page.goto(url, wait_until="load", timeout=15000)
                page.wait_for_timeout(1000)
                canvases = page.locator("canvas").evaluate_all(
                    "items => items.map(canvas => {"
                    "const width = canvas.width, height = canvas.height;"
                    "if (!width || !height) return {width, height, drawn_pixels: 0, non_blank: false};"
                    "try {"
                    "const context = canvas.getContext('2d');"
                    "if (!context) return {width, height, drawn_pixels: 0, non_blank: false};"
                    "const pixels = context.getImageData(0, 0, width, height).data;"
                    "let drawn_pixels = 0;"
                    "let first = null, variation = false;"
                    "for (let i = 3; i < pixels.length; i += 4)"
                    "if (pixels[i] !== 0) {"
                    "drawn_pixels++;"
                    "const color = [pixels[i-3], pixels[i-2], pixels[i-1], pixels[i]];"
                    "if (first === null) first = color;"
                    "else if (color.some((value, index) => value !== first[index])) variation = true;"
                    "}"
                    "let opacity = 1, element = canvas;"
                    "while (element) { const current = getComputedStyle(element);"
                    "if (current.display === 'none' || current.visibility === 'hidden' || current.visibility === 'collapse') opacity = 0;"
                    "opacity *= Number(current.opacity); element = element.parentElement; }"
                    "const rect = canvas.getBoundingClientRect();"
                    "const visible = opacity > 0 && rect.width > 0 && rect.height > 0 &&"
                    "rect.right > 0 && rect.bottom > 0 && rect.left < innerWidth && rect.top < innerHeight;"
                    "return {width, height, drawn_pixels, non_blank: visible && variation};"
                    "} catch (error) {"
                    "return {width, height, drawn_pixels: 0, non_blank: false, read_error: String(error)};"
                    "}"
                    "})"
                )
                return {
                    "page": str(page_path),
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
