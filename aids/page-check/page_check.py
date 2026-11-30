"""Inspect a local HTML page in headless Chromium and report browser signals."""

from __future__ import annotations

import json
import multiprocessing
import os
import signal
import socketserver
import stat
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
    def __init__(self, page_port):
        self.page_port = page_port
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
                        owner.outside_requests.append(target)
                        self.wfile.write(
                            b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                        )
                        return
                    if (
                        urlsplit(target).scheme in {"ws", "wss"}
                        or headers.get("upgrade", "").lower() == "websocket"
                    ):
                        owner.outside_requests.append(target)
                except (OSError, ValueError):
                    pass
                self.wfile.write(
                    b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                )

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.outside_requests = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def config(self):
        port = self.server.server_address[1]
        return {
            "server": f"http://127.0.0.1:{port}",
            "bypass": f"<-loopback>,127.0.0.1:{self.page_port}",
        }

    def start(self):
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class PageHandler(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass

    def do_GET(self):
        path = urlsplit(self.path).path
        try:
            body = read_page_asset(path)
        except OSError:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", PAGE_ROUTES[path])
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()


def inspect() -> dict:
    try:
        read_page_asset("/index.html")
    except FileNotFoundError as error:
        raise FileNotFoundError("HTML page not found: index.html") from error

    errors: list[str] = []
    outside_requests: list[str] = []
    page_server = ThreadingHTTPServer(("127.0.0.1", 0), PageHandler)
    page_server.daemon_threads = True
    page_thread = threading.Thread(target=page_server.serve_forever, daemon=True)
    page_thread.start()
    outside_blocker = OutsideBlocker(page_server.server_port)
    outside_blocker.start()
    try:
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(
                    headless=True,
                    args=["--disable-background-networking"],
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
                page_origin = f"http://127.0.0.1:{page_server.server_port}"

                def guard_request(route):
                    request_url = route.request.url
                    parsed = urlsplit(request_url)
                    if is_page_origin(parsed, page_server.server_port):
                        route.continue_()
                    else:
                        route.abort()

                context.on(
                    "request",
                    lambda request: outside_requests.append(request.url)
                    if not is_page_origin(urlsplit(request.url), page_server.server_port)
                    else None,
                )
                context.route("**/*", guard_request)
                page = context.new_page()
                page.on("console", lambda message: errors.append(message.text)
                        if message.type == "error" else None)
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"{page_origin}/index.html", wait_until="load", timeout=15000)
                page.wait_for_timeout(1000)
                canvases = page.locator("canvas").evaluate_all(
                    "async items => Promise.all(items.map(async canvas => {"
                    "const context = canvas.getContext('2d');"
                    "let width = canvas.width, height = canvas.height;"
                    "if (!context) return {width, height, drawn_pixels: 0, changed_between_samples: false};"
                    "let previous = null, changed = false, drawn_pixels = 0;"
                    "let previousWidth = null, previousHeight = null;"
                    f"for (let sample = 0; sample < {CANVAS_SAMPLE_COUNT}; sample++) {{"
                    "width = canvas.width; height = canvas.height;"
                    "const pixels = width && height ? context.getImageData(0, 0, width, height).data : new Uint8ClampedArray();"
                    "drawn_pixels = 0; for (let i = 3; i < pixels.length; i += 4) if (pixels[i] !== 0) drawn_pixels++;"
                    "if (previous && (width !== previousWidth || height !== previousHeight)) changed = true;"
                    "if (previous) { for (let i = 0; i < Math.min(pixels.length, previous.length); i++)"
                    "if (pixels[i] !== previous[i]) { changed = true; break; } }"
                    "previous = new Uint8ClampedArray(pixels);"
                    "previousWidth = width; previousHeight = height;"
                    f"if (sample + 1 < {CANVAS_SAMPLE_COUNT}) await new Promise(resolve => setTimeout(resolve, {CANVAS_SAMPLE_INTERVAL_MS}));"
                    "}"
                    "return {width, height, drawn_pixels, changed_between_samples: changed};"
                    "}))"
                )
                return {
                    "page": "index.html",
                    "canvases": canvases,
                    "console_errors": errors,
                    "outside_requests": outside_requests + outside_blocker.outside_requests,
                }
            finally:
                if context is not None:
                    context.close()
                browser.close()
    finally:
        outside_blocker.close()
        page_server.shutdown()
        page_server.server_close()
        page_thread.join(timeout=2)


def is_page_origin(parsed, page_port):
    try:
        return (
            parsed.scheme.lower() == "http"
            and parsed.hostname == "127.0.0.1"
            and parsed.port == page_port
        )
    except ValueError:
        return False


def inspect_in_child(connection):
    try:
        connection.send((True, inspect()))
    except BaseException as error:
        connection.send((False, str(error)))
    finally:
        connection.close()


def process_descendants(root_pid):
    result = subprocess.run(
        ["ps", "-axo", "pid=,ppid="],
        capture_output=True,
        text=True,
        check=True,
    )
    children = {}
    for line in result.stdout.splitlines():
        pid, parent = map(int, line.split())
        children.setdefault(parent, []).append(pid)
    descendants = []
    pending = [root_pid]
    while pending:
        parent = pending.pop()
        descendants.extend(children.get(parent, []))
        pending.extend(children.get(parent, []))
    return descendants


def terminate_process_tree(worker):
    descendants = process_descendants(worker.pid)
    process_ids = descendants + [worker.pid]
    for process_id in reversed(process_ids):
        try:
            os.kill(process_id, signal.SIGKILL)
        except ProcessLookupError:
            pass
    worker.join()
    while process_ids:
        result = subprocess.run(
            ["ps", "-o", "pid=,stat=", "-p", ",".join(map(str, process_ids))],
            capture_output=True,
            text=True,
            check=False,
        )
        alive = []
        for line in result.stdout.splitlines():
            pid, state = line.split(maxsplit=1)
            if not state.startswith("Z"):
                alive.append(int(pid))
        if not alive:
            break
        process_ids = alive
        time.sleep(0.02)


def run_with_deadline() -> tuple[bool, dict]:
    process_context = multiprocessing.get_context("spawn")
    receiver, sender = process_context.Pipe(duplex=False)
    worker = process_context.Process(target=inspect_in_child, args=(sender,))
    deadline = time.monotonic() + PAGE_CHECK_DEADLINE_SECONDS
    worker.start()
    sender.close()
    received = threading.Event()
    result_holder = {}

    def receive_result():
        try:
            result_holder["message"] = receiver.recv()
        except EOFError:
            result_holder["message"] = (
                False,
                f"page-check stopped without a report (exit {worker.exitcode})",
            )
        finally:
            received.set()

    receiver_thread = threading.Thread(target=receive_result, daemon=True)
    receiver_thread.start()
    if received.wait(max(0, deadline - time.monotonic())):
        succeeded, result = result_holder["message"]
        worker.join(max(0, deadline - time.monotonic()))
    else:
        if worker.is_alive():
            terminate_process_tree(worker)
            receiver_thread.join()
            receiver.close()
            return False, {"error": f"page-check timed out after {PAGE_CHECK_DEADLINE_SECONDS} seconds"}
        receiver_thread.join()
        succeeded, result = result_holder["message"]
    if worker.is_alive():
        terminate_process_tree(worker)
        receiver_thread.join()
        receiver.close()
        return False, {"error": f"page-check timed out after {PAGE_CHECK_DEADLINE_SECONDS} seconds"}
    receiver_thread.join()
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
