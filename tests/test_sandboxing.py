import os
import pytest
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

import config
import runner


@pytest.mark.skipif(
    not Path("/usr/bin/sandbox-exec").is_file(), reason="requires macOS sandbox-exec"
)
def test_every_registered_harness_runs_with_write_confinement(
    tmp_path, real_sandbox_launcher
):
    fake_home = Path(__file__).resolve().parent / f".sandbox-home-{uuid.uuid4().hex}"
    desktop = fake_home / "Desktop"
    fake_home.mkdir()
    desktop.mkdir()
    temp_probe = Path(tempfile.gettempdir()) / f"eval-sandbox-{uuid.uuid4().hex}"
    try:
        for harness_name in config.HARNESSES:
            ws = tmp_path / harness_name.replace("-", "_")
            ws.mkdir()
            env = dict(os.environ)
            harness_home = (
                ws / "harness-home" if harness_name == "opencode" else fake_home
            )
            symlink_escape = ws / "home-link"
            symlink_escape.symlink_to(fake_home, target_is_directory=True)
            env.update(
                {
                    "HOME": str(harness_home),
                    "EVAL_HARNESS_NAME": harness_name,
                    "TEST_RUN": str(ws / "inside.txt"),
                    "TEST_DESKTOP": str(desktop / "outside.txt"),
                    "TEST_HOME": str(fake_home / "outside.txt"),
                    "TEST_LINK": str(symlink_escape / "linked-outside.txt"),
                    "TEST_TEMP": str(temp_probe),
                }
            )
            script = (
                "import os, pathlib, sys\n"
                "pathlib.Path(os.environ['TEST_RUN']).write_text('allowed')\n"
                "pathlib.Path(os.environ['TEST_TEMP']).write_text('allowed')\n"
                "pathlib.Path(os.environ['TEST_TEMP']).unlink()\n"
                "for key in ('TEST_DESKTOP', 'TEST_HOME', 'TEST_LINK'):\n"
                "    try:\n"
                "        pathlib.Path(os.environ[key]).write_text('blocked')\n"
                "    except OSError as exc:\n"
                "        print(f'{key}: {exc}', file=sys.stderr)\n"
            )
            outcome, detail = runner._run_harness(
                [sys.executable, "-c", script],
                env,
                ws,
                10,
            )

            assert outcome == "ok", f"{harness_name}: {detail}"
            assert (ws / "inside.txt").read_text() == "allowed"
            assert not temp_probe.exists()
            assert not (desktop / "outside.txt").exists()
            assert not (fake_home / "outside.txt").exists()
            assert not (fake_home / "linked-outside.txt").exists()
            denials = (ws / "sandbox_denials.txt").read_text()
            assert "TEST_DESKTOP" in denials
            assert "TEST_HOME" in denials
            assert "TEST_LINK" in denials
    finally:
        shutil.rmtree(fake_home, ignore_errors=True)
        temp_probe.unlink(missing_ok=True)
