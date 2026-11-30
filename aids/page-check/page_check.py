"""Inspect a local HTML page in headless Chromium and report browser signals."""

from __future__ import annotations

import json
import ipaddress
import multiprocessing
import os
import signal
import socket
import socketserver
import stat
import sys
import threading
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


PAGE_ROUTES = {
    "/index.html": "text/html; charset=utf-8",
    "/styles.css": "text/css; charset=utf-8",
    "/app.js": "text/javascript; charset=utf-8",
}
PAGE_CHECK_DEADLINE_SECONDS = 45
CANVAS_SAMPLE_COUNT = 3
CANVAS_SAMPLE_INTERVAL_MS = 137


def read_page_asset(path: str) -> bytes:
    if path not in PAGE_ROUTES:
        raise FileNotFoundError(path)
    try:
        descriptor = os.open(path[1:], os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        raise FileNotFoundError(path) from error
    with os.fdopen(descriptor, "rb") as asset:
        if not stat.S_ISREG(os.fstat(asset.fileno()).st_mode):
            raise FileNotFoundError(path)
        return asset.read()


class OutsideBlocker:
    def __init__(self):
        self.origin_socket = socket.socket()
        self.origin_socket.bind(("127.0.0.1", 0))
        self.page_port = self.origin_socket.getsockname()[1]
        owner = self

        class Handler(socketserver.StreamRequestHandler):
            def respond(self, status: int, body: bytes = b"", content_type: str = "text/plain"):
                reason = {200: "OK", 403: "Forbidden", 404: "Not Found"}[status]
                self.wfile.write(
                    f"HTTP/1.1 {status} {reason}\r\n".encode("ascii")
                    + f"Content-Length: {len(body)}\r\n".encode("ascii")
                    + f"Content-Type: {content_type}\r\n".encode("ascii")
                    + b"Connection: close\r\n\r\n"
                    + body
                )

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
                        tunnel = urlsplit("//" + target)
                        host = tunnel.hostname or target.split(":", 1)[0]
                        port = tunnel.port
                        scheme = "wss" if port == 443 else "ws"
                        default_port = 443 if scheme == "wss" else 80
                        authority = host if port in (None, default_port) else f"{host}:{port}"
                        owner.remote_websockets.append(f"{scheme}://{authority}")
                        self.respond(403)
                        return
                    parsed = urlsplit(target)
                    is_websocket = (
                        parsed.scheme in {"ws", "wss"}
                        or headers.get("upgrade", "").lower() == "websocket"
                    )
                    if owner.is_page_origin(parsed):
                        if method.upper() != "GET" or is_websocket:
                            self.respond(404)
                            return
                        try:
                            body = read_page_asset(parsed.path)
                        except OSError:
                            self.respond(404)
                            return
                        self.respond(200, body, PAGE_ROUTES[parsed.path])
                        return
                    if is_websocket:
                        host = parsed.hostname or headers.get("host", "").split(":", 1)[0]
                        owner.remote_websockets.append(f"{parsed.scheme or 'ws'}://{host}{parsed.path or '/'}")
                    else:
                        owner.remote_requests.append(target)
                    self.respond(403)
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
        return {
            "server": f"http://127.0.0.1:{port}",
            "bypass": "<-loopback>",
        }

    def is_page_origin(self, parsed):
        try:
            return (
                parsed.scheme.lower() == "http"
                and parsed.hostname == "127.0.0.1"
                and parsed.port == self.page_port
            )
        except ValueError:
            return False

    def start(self):
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.origin_socket.close()


def inspect() -> dict:
    try:
        read_page_asset("/index.html")
    except FileNotFoundError as error:
        raise FileNotFoundError("HTML page not found: index.html") from error

    errors: list[str] = []
    outside_requests: list[str] = []
    outside_blocker = OutsideBlocker()
    outside_blocker.start()
    try:
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(
                    headless=True,
                    args=["--disable-background-networking", "--proxy-bypass-list=<-loopback>"],
                    proxy=outside_blocker.config,
                )
            except Exception as error:
                raise RuntimeError(f"Chromium launch failed: {error}") from error
            try:
                context = None
                context = browser.new_context(
                    viewport={"width": 800, "height": 600},
                    service_workers="block",
                )
                page_origin = f"http://127.0.0.1:{outside_blocker.page_port}"

                def guard_request(route):
                    request_url = route.request.url
                    parsed = urlsplit(request_url)
                    if outside_blocker.is_page_origin(parsed):
                        route.continue_()
                    else:
                        outside_requests.append(request_url)
                        route.abort()

                context.route("**/*", guard_request)
                page = context.new_page()
                page.on("console", lambda message: errors.append(message.text)
                        if message.type == "error" else None)
                page.on("pageerror", lambda error: errors.append(str(error)))
                def report_loopback_websocket(websocket):
                    parsed = urlsplit(websocket.url)
                    try:
                        is_loopback = ipaddress.ip_address(parsed.hostname).is_loopback
                    except (ValueError, TypeError):
                        is_loopback = parsed.hostname == "localhost"
                    if is_loopback:
                        outside_requests.append(websocket.url)

                page.on("websocket", report_loopback_websocket)
                page.goto(f"{page_origin}/index.html", wait_until="load", timeout=15000)
                page.wait_for_timeout(1000)
                canvases = page.locator("canvas").evaluate_all(
                    "async items => Promise.all(items.map(async canvas => {"
                    "const width = canvas.width, height = canvas.height;"
                    "const context = canvas.getContext('2d');"
                    "if (!width || !height || !context) return {width, height, drawn_pixels: 0, non_blank: false, changed_between_samples: false};"
                    "let previous = null, changed = false, drawn_pixels = 0;"
                    f"for (let sample = 0; sample < {CANVAS_SAMPLE_COUNT}; sample++) {{"
                    "const pixels = context.getImageData(0, 0, width, height).data;"
                    "drawn_pixels = 0; for (let i = 3; i < pixels.length; i += 4) if (pixels[i] !== 0) drawn_pixels++;"
                    "if (previous) { for (let i = 0; i < pixels.length; i++)"
                    "if (pixels[i] !== previous[i]) { changed = true; break; } }"
                    "previous = new Uint8ClampedArray(pixels);"
                    f"if (sample + 1 < {CANVAS_SAMPLE_COUNT}) await new Promise(resolve => setTimeout(resolve, {CANVAS_SAMPLE_INTERVAL_MS}));"
                    "}"
                    "return {width, height, drawn_pixels, non_blank: drawn_pixels > 0, changed_between_samples: changed};"
                    "}))"
                )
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
                if context is not None:
                    context.close()
                browser.close()
    finally:
        outside_blocker.close()


def inspect_in_child(connection):
    try:
        os.setsid()
        connection.send((True, inspect()))
    except BaseException as error:
        connection.send((False, str(error)))
    finally:
        connection.close()


def run_with_deadline() -> tuple[bool, dict]:
    process_context = multiprocessing.get_context("spawn")
    receiver, sender = process_context.Pipe(duplex=False)
    worker = process_context.Process(target=inspect_in_child, args=(sender,))
    deadline = time.monotonic() + PAGE_CHECK_DEADLINE_SECONDS
    worker.start()
    sender.close()
    if receiver.poll(max(0, deadline - time.monotonic())):
        try:
            succeeded, result = receiver.recv()
        except EOFError:
            succeeded, result = False, f"page-check stopped without a report (exit {worker.exitcode})"
        worker.join(max(0, deadline - time.monotonic()))
    else:
        succeeded, result = False, None
        if not worker.is_alive():
            result = f"page-check stopped without a report (exit {worker.exitcode})"
    if worker.is_alive():
        try:
            if os.getpgid(worker.pid) == worker.pid:
                os.killpg(worker.pid, signal.SIGKILL)
            else:
                worker.kill()
        except OSError:
            worker.kill()
        worker.join()
        receiver.close()
        return False, {"error": f"page-check timed out after {PAGE_CHECK_DEADLINE_SECONDS} seconds"}
    receiver.close()
    worker.close()
    if succeeded:
        return True, result
    return False, {"error": result}


def main() -> int:
    if len(sys.argv) != 1:
        print(json.dumps({"error": "page-check reads index.html from the task folder"}))
        return 1
    succeeded, result = run_with_deadline()
    print(json.dumps(result, indent=2))
    return 0 if succeeded else 1


if __name__ == "__main__":
    raise SystemExit(main())
