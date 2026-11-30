"""Offline behavior checks for the page-check aid's browser command."""

import json
import subprocess
import sys
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "aids" / "page-check" / "page_check.py"


def test_page_check_reports_canvas_console_errors_and_outside_requests(tmp_path):
    (tmp_path / "index.html").write_text(
        """<!doctype html>
<canvas width="16" height="12"></canvas>
<script>
const context = document.querySelector('canvas').getContext('2d');
context.fillRect(1, 1, 5, 4);
console.error('fixture console error');
fetch('https://outside.invalid/pixel').catch(() => {});
</script>
""",
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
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
        [sys.executable, str(SCRIPT)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["canvases"] == [
        {"width": 8, "height": 6, "drawn_pixels": 0, "non_blank": False}
    ]

    missing = subprocess.run(
        [sys.executable, str(SCRIPT), "missing.html"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert missing.returncode == 1
    assert "HTML page not found" in json.loads(missing.stdout)["error"]
