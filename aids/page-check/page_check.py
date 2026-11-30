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


class OutsideBlocker:
    def __init__(self, page_port):
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.rfile.readline(8192)
                self.wfile.write(
                    b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                )

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.page_port = page_port
        self.server = Server(("127.0.0.1", 0), Handler)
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

                context.route("**/*", guard_request)

                page = context.new_page()
                page_session = context.new_cdp_session(page)
                page_session.send("Network.enable")

                def report_url(url):
                    parsed = urlsplit(url)
                    if parsed.scheme.lower() not in {"http", "https", "ws", "wss"}:
                        return
                    if is_page_origin(parsed, page_server.server_port):
                        return
                    if is_page_websocket(parsed, page_server.server_port):
                        return
                    outside_requests.append(url)

                page_session.on(
                    "Network.requestWillBeSent",
                    lambda event: report_url(event["request"]["url"]),
                )
                page_session.on(
                    "Network.webSocketCreated",
                    lambda event: report_url(event["url"]),
                )

                def report_worker_event(event):
                    try:
                        message = json.loads(event["message"])
                    except (KeyError, json.JSONDecodeError):
                        return
                    method = message.get("method")
                    params = message.get("params", {})
                    if method == "Network.requestWillBeSent":
                        report_url(params.get("request", {}).get("url", ""))
                    elif method == "Network.webSocketCreated":
                        report_url(params.get("url", ""))

                page_session.on("Target.receivedMessageFromTarget", report_worker_event)

                def attach_worker(event):
                    target = event.get("targetInfo", {})
                    if target.get("type") not in {"worker", "shared_worker", "service_worker"}:
                        return
                    session_id = event["sessionId"]
                    for command_id, method in enumerate(
                        ("Network.enable", "Runtime.runIfWaitingForDebugger"), start=1
                    ):
                        page_session.send(
                            "Target.sendMessageToTarget",
                            {
                                "sessionId": session_id,
                                "message": json.dumps({"id": command_id, "method": method}),
                            },
                        )

                page_session.on("Target.attachedToTarget", attach_worker)
                page_session.send(
                    "Target.setAutoAttach",
                    {
                        "autoAttach": True,
                        "waitForDebuggerOnStart": True,
                        "flatten": False,
                    },
                )
                page_session.send("Target.setDiscoverTargets", {"discover": True})
                page.on("console", lambda message: errors.append(message.text)
                        if message.type == "error" else None)
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"{page_origin}/index.html", wait_until="load", timeout=15000)
                page.wait_for_timeout(1000)
                canvases = page.locator("canvas").evaluate_all(
                    "items => items.map(canvas => {"
                    "const context = canvas.getContext('2d');"
                    "const width = canvas.width, height = canvas.height;"
                    "if (!context || !width || !height) return {width, height, drawn_pixels: 0};"
                    "const pixels = context.getImageData(0, 0, width, height).data;"
                    "let drawn_pixels = 0; for (let i = 3; i < pixels.length; i += 4) if (pixels[i] !== 0) drawn_pixels++;"
                    "return {width, height, drawn_pixels};"
                    "})"
                )
                return {
                    "page": "index.html",
                    "canvases": canvases,
                    "console_errors": errors,
                    "outside_requests": outside_requests,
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


def is_page_websocket(parsed, page_port):
    try:
        return (
            parsed.scheme.lower() in {"ws", "wss"}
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
        ["ps", "-axo", "pid=,ppid=,pgid=,command="],
        capture_output=True,
        text=True,
        check=True,
        timeout=1,
    )
    processes = []
    for line in result.stdout.splitlines():
        fields = line.strip().split(None, 3)
        if len(fields) == 4:
            pid, parent, group = map(int, fields[:3])
            processes.append({"pid": pid, "parent": parent, "group": group})
    children = {}
    for process in processes:
        children.setdefault(process["parent"], []).append(process)
    descendants = []
    pending = [root_pid]
    while pending:
        parent = pending.pop()
        for child in children.get(parent, []):
            descendants.append(child)
            pending.append(child["pid"])
    return descendants


def terminate_process_groups(worker):
    descendants = process_descendants(worker.pid)
    group_ids = {
        process["group"] for process in descendants if process["group"] != os.getpgrp()
    }
    for group_id in group_ids:
        try:
            os.killpg(group_id, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        os.kill(worker.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    worker.join(timeout=0.25)
    deadline = time.monotonic() + 2
    while group_ids and time.monotonic() < deadline:
        remaining = set()
        for group_id in group_ids:
            try:
                os.killpg(group_id, 0)
                remaining.add(group_id)
            except ProcessLookupError:
                pass
        group_ids = remaining
        if group_ids:
            time.sleep(0.05)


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
        except (EOFError, OSError):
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
            terminate_process_groups(worker)
            receiver_thread.join(timeout=0.25)
            receiver.close()
            return False, {"error": f"page-check timed out after {PAGE_CHECK_DEADLINE_SECONDS} seconds"}
        receiver_thread.join(timeout=0.25)
        if not received.is_set():
            receiver.close()
            return False, {"error": f"page-check timed out after {PAGE_CHECK_DEADLINE_SECONDS} seconds"}
        succeeded, result = result_holder["message"]
    if worker.is_alive():
        terminate_process_groups(worker)
        receiver_thread.join(timeout=0.25)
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
