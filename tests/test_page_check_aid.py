"""Offline behavior checks for the page-check aid's browser command."""

import json
import subprocess
from pathlib import Path

import aid


SCRIPT = Path(__file__).resolve().parents[1] / "aids" / "page-check" / "page_check.py"
PYTHON = aid.PAGE_CHECK_PYTHON


def test_page_check_runtime_launches_chromium():
    assert aid.verify_runtime(aid.resolve("page-check")) is None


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
        {"width": 16, "height": 12, "drawn_pixels": 20, "non_blank": True}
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
        {"width": 8, "height": 6, "drawn_pixels": 0, "non_blank": False}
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


def test_page_check_uses_visible_variation_and_blocks_private_files_and_websockets(tmp_path):
    (tmp_path / "harness_stdout.txt").write_text("private transcript", encoding="utf-8")
    (tmp_path / ".secret").write_text("private dotfile", encoding="utf-8")
    (tmp_path / "sw.js").write_text(
        "self.addEventListener('install', event => event.waitUntil(fetch('https://outside.invalid/service-worker')));",
        encoding="utf-8",
    )
    (tmp_path / "worker.js").write_text(
        "postMessage('started'); new WebSocket('wss://outside.invalid/worker');",
        encoding="utf-8",
    )
    (tmp_path / "index.html").write_text(
        """<!doctype html>
<canvas id="uniform" width="4" height="4"></canvas>
<canvas id="hidden" width="4" height="4" style="display:none"></canvas>
<script>
const uniform = document.querySelector('#uniform').getContext('2d');
uniform.fillStyle = 'red'; uniform.fillRect(0, 0, 4, 4);
const hidden = document.querySelector('#hidden').getContext('2d');
hidden.fillStyle = 'red'; hidden.fillRect(0, 0, 4, 4);
fetch('/harness_stdout.txt').then(r => console.error('TRANSCRIPT:' + r.status));
fetch('/.secret').then(r => console.error('DOTFILE:' + r.status));
navigator.serviceWorker.register('/sw.js');
new WebSocket('wss://outside.invalid/page');
const worker = new Worker('/worker.js');
worker.onmessage = event => console.error('WORKER:' + event.data);
</script>""",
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
    assert [canvas["non_blank"] for canvas in report["canvases"]] == [False, False]
    assert "TRANSCRIPT:404" in report["console_errors"]
    assert "DOTFILE:404" in report["console_errors"]
    assert "WORKER:started" in report["console_errors"]
    assert "wss://outside.invalid/page" in report["outside_requests"]
    assert "wss://outside.invalid" in report["outside_requests"]
    assert not any("service-worker" in url for url in report["outside_requests"])
