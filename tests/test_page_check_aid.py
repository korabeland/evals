"""Offline behavior checks for the page-check aid's browser command."""

import importlib.util
import json
import socketserver
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

import aid


SCRIPT = Path(__file__).resolve().parents[1] / "aids" / "page-check" / "page_check.py"
PYTHON = sys.executable


def test_page_check_runtime_launches_chromium(monkeypatch):
    monkeypatch.setattr(aid, "PAGE_CHECK_PYTHON", sys.executable)
    assert aid.verify_page_check_runtime() is None


def test_page_check_reports_canvas_console_errors_and_outside_requests(tmp_path):
    (tmp_path / "styles.css").write_text(
        "canvas { color: rgb(12, 34, 56); }", encoding="utf-8"
    )
    (tmp_path / "app.js").write_text(
        """const canvas = document.querySelector('canvas');
window.addEventListener('load', () => setTimeout(() => {
  if (getComputedStyle(canvas).color !== 'rgb(12, 34, 56)') return;
  const context = canvas.getContext('2d');
  context.fillStyle = 'red';
  context.fillRect(1, 1, 5, 4);
  context.fillStyle = 'blue';
  context.fillRect(1, 1, 1, 1);
  console.error('fixture console error');
  fetch('https://outside.invalid/pixel').catch(() => {});
}, 250));
""",
        encoding="utf-8",
    )
    (tmp_path / "index.html").write_text(
        """<!doctype html>
<link rel="stylesheet" href="/styles.css">
<canvas width="16" height="12"></canvas>
<script src="/app.js"></script>
""",
        encoding="utf-8",
    )

    result = subprocess.run(
        [PYTHON, str(SCRIPT)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["canvases"] == [
        {
            "width": 16,
            "height": 12,
            "non_transparent_pixels": 20,
        }
    ]
    assert "fixture console error" in report["console_errors"]
    assert report["outside_requests"] == ["https://outside.invalid/pixel"]


def test_page_check_reports_blank_canvas_and_missing_file(tmp_path):
    (tmp_path / "index.html").write_text(
        '<canvas width="8" height="6"></canvas>', encoding="utf-8"
    )
    result = subprocess.run(
        [PYTHON, str(SCRIPT)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["canvases"] == [
        {
            "width": 8,
            "height": 6,
            "non_transparent_pixels": 0,
        }
    ]

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    missing = subprocess.run(
        [PYTHON, str(SCRIPT)],
        cwd=empty_dir,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert missing.returncode == 1
    assert "HTML page not found" in json.loads(missing.stdout)["error"]


@pytest.mark.parametrize(
    "failure",
    ["navigation", "sampling", "browser_close", "document_status", "navigation_and_close"],
)
def test_page_check_preserves_diagnostics_on_failure(tmp_path, monkeypatch, failure):
    (tmp_path / "index.html").write_text("<!doctype html>", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    spec = importlib.util.spec_from_file_location("page_check_under_test", SCRIPT)
    page_check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(page_check)

    class Session:
        callbacks = {}

        def send(self, _method):
            pass

        def on(self, event, callback):
            self.callbacks[event] = callback

    class Page:
        def __init__(self):
            self.session = Session()
            self.handlers = {}

        def on(self, event, callback):
            self.handlers[event] = callback

        def goto(self, *_args, **_kwargs):
            self.handlers["console"](SimpleNamespace(type="error", text="startup error"))
            self.session.callbacks["Network.requestWillBeSent"](
                {"request": {"url": "https://outside.invalid/seen"}}
            )
            if failure in {"navigation", "navigation_and_close"}:
                raise RuntimeError("navigation failed")
            if failure == "document_status":
                return SimpleNamespace(status=404)
            return SimpleNamespace(status=200)

        def wait_for_timeout(self, _milliseconds):
            pass

        def locator(self, _selector):
            class Locator:
                def evaluate_all(self, _expression):
                    if failure == "sampling":
                        raise RuntimeError("sampling failed")
                    return []

            return Locator()

    class Context:
        def __init__(self):
            self.page = Page()

        def new_page(self):
            return self.page

        def new_cdp_session(self, _page):
            return self.page.session

        def close(self):
            pass

    class Browser:
        def __init__(self):
            self.context = Context()

        def new_context(self, **_kwargs):
            return self.context

        def close(self):
            if failure in {"browser_close", "navigation_and_close"}:
                raise RuntimeError("browser close failed")

    class Driver:
        def __enter__(self):
            return SimpleNamespace(chromium=self)

        def __exit__(self, *_args):
            pass

        def launch(self, **_kwargs):
            return Browser()

    monkeypatch.setattr(page_check, "sync_playwright", Driver)

    succeeded, report = page_check.inspect()

    assert not succeeded
    expected_error = {
        "document_status": "HTML page returned HTTP 404",
        "navigation_and_close": "navigation failed",
    }.get(failure, f"{failure.replace('_', ' ')} failed")
    assert report["error"] == expected_error
    assert report["console_errors"] == ["startup error"]
    assert report["outside_requests"] == ["https://outside.invalid/seen"]


def test_page_check_reports_settled_canvas_and_blocks_private_files_and_websockets(tmp_path):
    class HTTPProbe(BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.received.set()
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, _format, *_args):
            pass

    class WebSocketProbe(socketserver.StreamRequestHandler):
        def handle(self):
            self.server.connected.set()

    class ProbeServer(socketserver.ThreadingTCPServer):
        daemon_threads = True

    websocket_server = ProbeServer(("127.0.0.1", 0), WebSocketProbe)
    websocket_server.connected = threading.Event()
    websocket_thread = threading.Thread(target=websocket_server.serve_forever, daemon=True)
    websocket_thread.start()
    http_server = ThreadingHTTPServer(("127.0.0.1", 0), HTTPProbe)
    http_server.received = threading.Event()
    http_thread = threading.Thread(target=http_server.serve_forever, daemon=True)
    http_thread.start()
    (tmp_path / "harness_stdout.txt").write_text("private transcript", encoding="utf-8")
    (tmp_path / "harness_stderr.txt").write_text("private diagnostics", encoding="utf-8")
    (tmp_path / "HARNESS_STDOUT.TXT").write_text("private case variant", encoding="utf-8")
    (tmp_path / ".secret").write_text("private dotfile", encoding="utf-8")
    (tmp_path / "transcript-copy.txt").write_text("private symlink target", encoding="utf-8")
    (tmp_path / "styles.css").symlink_to("transcript-copy.txt")
    (tmp_path / "index.html").write_text(
        """<!doctype html>
<link rel="stylesheet" href="/styles.css">
<canvas id="uniform" width="4" height="4" style="background:linear-gradient(red, blue)"></canvas>
<canvas id="hidden" width="4" height="4" style="display:none"></canvas>
<canvas id="occluded" width="4" height="4" style="position:absolute;left:20px;top:20px;z-index:1"></canvas>
<canvas id="css-only" width="4" height="4" style="background:linear-gradient(red, blue)"></canvas>
<canvas id="transferred" width="4" height="4"></canvas>
<canvas id="zero-area" width="0" height="4"></canvas>
<canvas id="zero-height" width="4" height="0"></canvas>
<div style="position:absolute;left:20px;top:20px;width:4px;height:4px;background:blue;z-index:2"></div>
<script>
const uniform = document.querySelector('#uniform').getContext('2d');
document.querySelector('#transferred').transferControlToOffscreen();
const hidden = document.querySelector('#hidden').getContext('2d');
hidden.fillStyle = 'red'; hidden.fillRect(0, 0, 4, 4);
const occluded = document.querySelector('#occluded').getContext('2d');
occluded.fillStyle = 'red'; occluded.fillRect(0, 0, 4, 4);
fetch('/harness_stdout.txt').then(r => console.error('TRANSCRIPT:' + r.status));
fetch('/harness_stderr.txt').then(r => console.error('STDERR:' + r.status));
fetch('/HARNESS_STDOUT.TXT').then(r => console.error('CASE:' + r.status));
fetch('/.secret').then(r => console.error('DOTFILE:' + r.status));
fetch('/styles.css').then(r => console.error('SYMLINK:' + r.status));
fetch('https://outside.invalid/favicon.ico').catch(() => {});
fetch('/index.html', {method: 'POST'}).then(r => console.error('POST:' + r.status));
fetch('/index.html', {method: 'HEAD'}).then(r => console.error('HEAD:' + r.status));
fetch('http://127.0.0.1:__HTTP_PORT__/dev.js').catch(() => console.error('LOCAL_DEV_BLOCKED'));
new WebSocket('wss://outside.invalid/page');
new WebSocket('ws://127.0.0.1:__WEBSOCKET_PORT__/devsocket');
window.addEventListener('load', () => setTimeout(() => {
  uniform.fillStyle = 'red'; uniform.fillRect(1, 1, 2, 2);
}, 250));
</script>""".replace("__WEBSOCKET_PORT__", str(websocket_server.server_address[1])).replace(
            "__HTTP_PORT__", str(http_server.server_port)
        ),
        encoding="utf-8",
    )

    try:
        result = subprocess.run(
            [PYTHON, str(SCRIPT)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=30,
        )
    finally:
        http_server.shutdown()
        http_server.server_close()
        websocket_server.shutdown()
        websocket_server.server_close()

    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["canvases"] == [
        {"width": 4, "height": 4, "non_transparent_pixels": 4},
        {"width": 4, "height": 4, "non_transparent_pixels": 16},
        {"width": 4, "height": 4, "non_transparent_pixels": 16},
        {"width": 4, "height": 4, "non_transparent_pixels": 0},
        {"width": 4, "height": 4, "non_transparent_pixels": None},
        {"width": 0, "height": 4, "non_transparent_pixels": 0},
        {"width": 4, "height": 0, "non_transparent_pixels": 0},
    ]
    assert "TRANSCRIPT:404" in report["console_errors"]
    assert "STDERR:404" in report["console_errors"]
    assert "CASE:404" in report["console_errors"]
    assert "DOTFILE:404" in report["console_errors"]
    assert "SYMLINK:404" in report["console_errors"]
    assert "POST:404" in report["console_errors"]
    assert "HEAD:404" in report["console_errors"]
    assert "LOCAL_DEV_BLOCKED" in report["console_errors"]
    assert report["outside_requests"].count(
        f"http://127.0.0.1:{http_server.server_port}/dev.js"
    ) == 1
    assert report["outside_requests"].count("wss://outside.invalid/page") == 1
    assert report["outside_requests"].count("https://outside.invalid/favicon.ico") == 1
    assert report["outside_requests"].count(
        f"ws://127.0.0.1:{websocket_server.server_address[1]}/devsocket"
    ) == 1
    assert not http_server.received.is_set()
    assert not websocket_server.connected.is_set()
