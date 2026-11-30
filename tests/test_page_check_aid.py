"""Offline behavior checks for the page-check aid's browser command."""

import base64
import hashlib
import json
import socketserver
import subprocess
import sys
import threading
from pathlib import Path

import aid


SCRIPT = Path(__file__).resolve().parents[1] / "aids" / "page-check" / "page_check.py"
PYTHON = sys.executable


def test_page_check_runtime_launches_chromium(monkeypatch):
    monkeypatch.setattr(aid, "PAGE_CHECK_PYTHON", sys.executable)
    assert aid.verify_page_check_runtime() is None


def test_page_check_reports_canvas_console_errors_and_outside_requests(tmp_path):
    (tmp_path / "index.html").write_text(
        """<!doctype html>
<canvas width="16" height="12"></canvas>
<script>
const context = document.querySelector('canvas').getContext('2d');
context.fillStyle = 'red';
context.fillRect(1, 1, 5, 4);
context.fillStyle = 'blue';
context.fillRect(1, 1, 1, 1);
console.error('fixture console error');
fetch('https://outside.invalid/pixel').catch(() => {});
</script>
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
            "drawn_pixels": 20,
            "changed_between_samples": False,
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
            "drawn_pixels": 0,
            "changed_between_samples": False,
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


def test_page_check_reports_canvas_samples_and_blocks_private_files_and_websockets(tmp_path):
    class WebSocketProbe(socketserver.StreamRequestHandler):
        def handle(self):
            headers = {}
            while True:
                line = self.rfile.readline().decode("latin1")
                if not line or line in ("\r\n", "\n"):
                    break
                key, _, value = line.partition(":")
                headers[key.lower()] = value.strip()
            accept = base64.b64encode(
                hashlib.sha1(
                    (headers["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()
                ).digest()
            ).decode()
            self.wfile.write(
                f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode()
            )

    class ProbeServer(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    websocket_server = ProbeServer(("127.0.0.1", 0), WebSocketProbe)
    websocket_thread = threading.Thread(target=websocket_server.serve_forever, daemon=True)
    websocket_thread.start()
    (tmp_path / "harness_stdout.txt").write_text("private transcript", encoding="utf-8")
    (tmp_path / "harness_stderr.txt").write_text("private diagnostics", encoding="utf-8")
    (tmp_path / "HARNESS_STDOUT.TXT").write_text("private case variant", encoding="utf-8")
    (tmp_path / ".secret").write_text("private dotfile", encoding="utf-8")
    (tmp_path / "app.js").write_text(
        "self.addEventListener('install', event => event.waitUntil(fetch('https://outside.invalid/service-worker')));",
        encoding="utf-8",
    )
    (tmp_path / "transcript-copy.txt").write_text("private symlink target", encoding="utf-8")
    (tmp_path / "styles.css").symlink_to("transcript-copy.txt")
    (tmp_path / "index.html").write_text(
        """<!doctype html>
<link rel="stylesheet" href="/styles.css">
<canvas id="uniform" width="4" height="4" style="background:linear-gradient(red, blue)"></canvas>
<canvas id="hidden" width="4" height="4" style="display:none"></canvas>
<canvas id="occluded" width="4" height="4" style="position:absolute;left:20px;top:20px;z-index:1"></canvas>
<canvas id="css-only" width="4" height="4" style="background:linear-gradient(red, blue)"></canvas>
<canvas id="animated" width="4" height="4"></canvas>
<canvas id="resized" width="4" height="4"></canvas>
<div style="position:absolute;left:20px;top:20px;width:4px;height:4px;background:blue;z-index:2"></div>
<script>
const uniform = document.querySelector('#uniform').getContext('2d');
uniform.fillStyle = 'red'; uniform.fillRect(1, 1, 2, 2);
const hidden = document.querySelector('#hidden').getContext('2d');
hidden.fillStyle = 'red'; hidden.fillRect(0, 0, 4, 4);
const occluded = document.querySelector('#occluded').getContext('2d');
occluded.fillStyle = 'red'; occluded.fillRect(0, 0, 4, 4);
const animated = document.querySelector('#animated').getContext('2d');
let animationFrame = 0;
function animateCanvas() {
  animated.fillStyle = `rgb(${animationFrame++ % 255}, 0, 0)`;
  animated.fillRect(0, 0, 4, 4);
  requestAnimationFrame(animateCanvas);
}
animateCanvas();
window.addEventListener('load', () => setTimeout(() => {
  const resized = document.querySelector('#resized');
  resized.width = 8; resized.height = 8;
  resized.getContext('2d').fillRect(7, 7, 1, 1);
}, 1050));
fetch('/harness_stdout.txt').then(r => console.error('TRANSCRIPT:' + r.status));
fetch('/harness_stderr.txt').then(r => console.error('STDERR:' + r.status));
fetch('/HARNESS_STDOUT.TXT').then(r => console.error('CASE:' + r.status));
fetch('/.secret').then(r => console.error('DOTFILE:' + r.status));
fetch('/worker.js').then(r => console.error('WORKER_FILE:' + r.status));
fetch('/styles.css').then(r => console.error('SYMLINK:' + r.status));
fetch('/app.js').then(r => console.error('APP:' + r.status));
fetch('/index.html', {method: 'POST'}).then(r => console.error('POST:' + r.status));
fetch('/index.html', {method: 'HEAD'}).then(r => console.error('HEAD:' + r.status));
fetch(`http://127.0.0.1:${Number(location.port) + 1}/dev.js`).catch(() => console.error('LOCAL_DEV_BLOCKED'));
navigator.serviceWorker.register('/app.js');
const pageSocket = new WebSocket('wss://outside.invalid/page');
pageSocket.onopen = () => console.error('PAGE_WS_OPEN');
const localSocket = new WebSocket('ws://127.0.0.1:__WEBSOCKET_PORT__/devsocket');
    localSocket.onopen = () => console.error('LOCAL_WS_OPEN');
    localSocket.onerror = () => console.error('LOCAL_WS_BLOCKED');
const worker = new Worker(URL.createObjectURL(new Blob([
  "postMessage('started'); const socket = new WebSocket('wss://outside.invalid/worker'); socket.onopen = () => postMessage('worker-socket-open');"
], {type: 'text/javascript'})));
worker.onmessage = event => console.error('WORKER:' + event.data);
</script>""".replace("__WEBSOCKET_PORT__", str(websocket_server.server_address[1])),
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
        websocket_server.shutdown()
        websocket_server.server_close()
        websocket_thread.join(timeout=2)

    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert [canvas["drawn_pixels"] for canvas in report["canvases"][:4]] == [4, 16, 16, 0]
    assert report["canvases"][4]["drawn_pixels"] == 16
    assert report["canvases"][4]["changed_between_samples"] is True
    assert report["canvases"][5] == {
        "width": 8,
        "height": 8,
        "drawn_pixels": 1,
        "changed_between_samples": True,
    }
    assert "TRANSCRIPT:404" in report["console_errors"]
    assert "STDERR:404" in report["console_errors"]
    assert "CASE:404" in report["console_errors"]
    assert "DOTFILE:404" in report["console_errors"]
    assert "WORKER_FILE:404" in report["console_errors"]
    assert "SYMLINK:404" in report["console_errors"]
    assert "APP:200" in report["console_errors"]
    assert "POST:404" in report["console_errors"]
    assert "HEAD:404" in report["console_errors"]
    assert "LOCAL_DEV_BLOCKED" in report["console_errors"]
    assert "WORKER:started" in report["console_errors"]
    assert "PAGE_WS_OPEN" not in report["console_errors"]
    assert "LOCAL_WS_OPEN" not in report["console_errors"]
    assert "LOCAL_WS_BLOCKED" in report["console_errors"]
    assert "worker-socket-open" not in report["console_errors"]
    assert report["outside_requests"].count("outside.invalid:443") == 2
    assert any(url.startswith("http://127.0.0.1:") and "/dev.js" in url for url in report["outside_requests"])
    assert any(
        f"127.0.0.1:{websocket_server.server_address[1]}" in url
        for url in report["outside_requests"]
    )
    assert not any("service-worker" in url for url in report["outside_requests"])
