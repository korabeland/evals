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


def open_page_asset(path: str) -> int:
    if path not in PAGE_ROUTES:
        raise FileNotFoundError(path)
    try:
        descriptor = os.open(path[1:], os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as error:
        raise FileNotFoundError(path) from error
    try:
        is_regular_file = stat.S_ISREG(os.fstat(descriptor).st_mode)
    except OSError as error:
        os.close(descriptor)
        raise FileNotFoundError(path) from error
    if not is_regular_file:
        os.close(descriptor)
        raise FileNotFoundError(path)
    return descriptor


def read_page_asset(path: str) -> bytes:
    with os.fdopen(open_page_asset(path), "rb") as asset:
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
    def __init__(self, page_origin):
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.rfile.readline(8192)
                self.wfile.write(
                    b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                )

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True

        self.page_origin = page_origin
        self.server = Server(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def config(self):
        port = self.server.server_address[1]
        return {
            "server": f"http://127.0.0.1:{port}",
            "bypass": f"<-loopback>,{self.page_origin}",
        }

    def start(self):
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def inspect() -> tuple[bool, dict]:
    try:
        os.close(open_page_asset("/index.html"))
    except FileNotFoundError as error:
        raise FileNotFoundError("HTML page not found: index.html") from error

    errors: list[str] = []
    outside_requests: list[str] = []
    report = {
        "page": "index.html",
        "canvases": [],
        "console_errors": errors,
        "outside_requests": outside_requests,
    }
    page_server = ThreadingHTTPServer(("127.0.0.1", 0), PageHandler)
    page_thread = threading.Thread(target=page_server.serve_forever, daemon=True)
    page_thread.start()
    page_origin = f"http://127.0.0.1:{page_server.server_port}"
    outside_blocker = OutsideBlocker(page_origin)
    outside_blocker.start()
    context = None
    try:
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(
                    headless=True,
                    proxy=outside_blocker.config,
                )
            except Exception as error:
                raise RuntimeError(f"Chromium launch failed: {error}") from error
            try:
                context = browser.new_context(
                    viewport={"width": 800, "height": 600},
                )

                page = context.new_page()
                page_session = context.new_cdp_session(page)
                page_session.send("Network.enable")

                def report_url(url):
                    parsed = urlsplit(url)
                    if parsed.scheme.lower() not in {"http", "https", "ws", "wss"}:
                        return
                    if is_page_origin(parsed, page_origin):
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

                page.on(
                    "console",
                    lambda message: (
                        errors.append(message.text) if message.type == "error" else None
                    ),
                )
                page.on("pageerror", lambda error: errors.append(str(error)))
                response = page.goto(
                    f"{page_origin}/index.html", wait_until="load", timeout=15000
                )
                if not 200 <= response.status < 300:
                    raise RuntimeError(f"HTML page returned HTTP {response.status}")
                page.wait_for_timeout(1000)
                canvases = page.locator("canvas").evaluate_all(
                    "items => items.map(canvas => {"
                    "const width = canvas.width, height = canvas.height;"
                    "if (!width || !height) return {width, height, non_transparent_pixels: 0};"
                    "try {"
                    "const context = canvas.getContext('2d');"
                    "if (!context) return {width, height, non_transparent_pixels: null};"
                    "const pixels = context.getImageData(0, 0, width, height).data;"
                    "let non_transparent_pixels = 0; for (let i = 3; i < pixels.length; i += 4) if (pixels[i] !== 0) non_transparent_pixels++;"
                    "return {width, height, non_transparent_pixels};"
                    "} catch {"
                    "return {width, height, non_transparent_pixels: null};"
                    "}"
                    "})"
                )
                report["canvases"] = canvases
            except Exception as error:
                report.setdefault("error", str(error) or type(error).__name__)
            finally:
                if context is not None:
                    try:
                        context.close()
                    except Exception as error:
                        report.setdefault("error", str(error) or type(error).__name__)
                try:
                    browser.close()
                except Exception as error:
                    report.setdefault("error", str(error) or type(error).__name__)
    except Exception as error:
        report.setdefault("error", str(error) or type(error).__name__)
    finally:
        try:
            outside_blocker.close()
        except Exception as error:
            report.setdefault("error", str(error) or type(error).__name__)
        try:
            page_server.shutdown()
        except Exception as error:
            report.setdefault("error", str(error) or type(error).__name__)
        try:
            page_server.server_close()
        except Exception as error:
            report.setdefault("error", str(error) or type(error).__name__)
    return "error" not in report, report


def is_page_origin(parsed, page_origin):
    expected = urlsplit(page_origin)
    try:
        return (
            parsed.scheme.lower() == expected.scheme
            and parsed.hostname == expected.hostname
            and parsed.port == expected.port
        )
    except ValueError:
        return False


def inspect_in_child(connection):
    try:
        connection.send(inspect())
    except BaseException as error:
        connection.send((False, {"error": str(error) or type(error).__name__}))
    finally:
        connection.close()


def process_descendants(root_pid):
    result = subprocess.run(
        ["ps", "-axo", "pid=,ppid=,pgid="],
        capture_output=True,
        text=True,
        check=True,
        timeout=1,
    )
    processes = []
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) == 3:
            try:
                pid, parent, group = map(int, fields)
            except ValueError:
                continue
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
    try:
        descendants = process_descendants(worker.pid)
    except (OSError, subprocess.SubprocessError, ValueError):
        descendants = []
    group_ids = {
        process["group"] for process in descendants if process["group"] != os.getpgrp()
    }
    for group_id in group_ids:
        try:
            os.killpg(group_id, signal.SIGKILL)
        except OSError:
            pass
    try:
        os.kill(worker.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        worker.join(timeout=0.25)
    except (AssertionError, OSError, ValueError):
        pass
    deadline = time.monotonic() + 2
    while group_ids and time.monotonic() < deadline:
        remaining = set()
        for group_id in group_ids:
            try:
                os.killpg(group_id, 0)
                remaining.add(group_id)
            except OSError:
                pass
        group_ids = remaining
        if group_ids:
            time.sleep(0.05)


def exit_timeout():
    report = {
        "error": f"page-check timed out after {PAGE_CHECK_DEADLINE_SECONDS} seconds"
    }
    print(json.dumps(report, indent=2), flush=True)
    os._exit(1)


def terminate_worker_and_exit_timeout(worker):
    try:
        terminate_process_groups(worker)
    except Exception:
        pass
    exit_timeout()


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
                {
                    "error": f"page-check stopped without a report (exit {worker.exitcode})"
                },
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
            terminate_worker_and_exit_timeout(worker)
        receiver_thread.join(timeout=0.25)
        if not received.is_set():
            exit_timeout()
        succeeded, result = result_holder["message"]
    if worker.is_alive():
        terminate_worker_and_exit_timeout(worker)
    receiver_thread.join()
    receiver.close()
    worker.close()
    return succeeded, result


def main() -> int:
    if len(sys.argv) != 1:
        print(json.dumps({"error": "page-check reads index.html from the task folder"}))
        return 1
    succeeded, result = run_with_deadline()
    print(json.dumps(result, indent=2))
    return 0 if succeeded else 1


if __name__ == "__main__":
    raise SystemExit(main())
