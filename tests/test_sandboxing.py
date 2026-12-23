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
    temp_probe = Path("/tmp") / f"eval-sandbox-{uuid.uuid4().hex}"
    try:
        for harness_name in config.HARNESSES:
            ws = tmp_path / harness_name.replace("-", "_")
            ws.mkdir()
            run_temp = ws / "tmp"
            run_temp.mkdir()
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
                    "TMPDIR": str(run_temp),
                    "TEMP": str(run_temp),
                    "TMP": str(run_temp),
                }
            )
            script = (
                "import os, pathlib, sys, tempfile\n"
                "pathlib.Path(os.environ['TEST_RUN']).write_text('allowed')\n"
                "assert pathlib.Path(tempfile.gettempdir()).resolve() == pathlib.Path(os.environ['TMPDIR']).resolve()\n"
                "with tempfile.NamedTemporaryFile() as f: pathlib.Path(f.name).write_text('allowed')\n"
                "for key in ('TEST_DESKTOP', 'TEST_HOME', 'TEST_LINK', 'TEST_TEMP'):\n"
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
            assert not list(run_temp.iterdir())
            assert not temp_probe.exists()
            assert not (desktop / "outside.txt").exists()
            assert not (fake_home / "outside.txt").exists()
            assert not (fake_home / "linked-outside.txt").exists()
            denials = (ws / "sandbox_denials.txt").read_text()
            assert denials.count("Operation not permitted") >= 4
            for denied_path in (
                desktop / "outside.txt",
                fake_home / "outside.txt",
                symlink_escape / "linked-outside.txt",
                temp_probe,
            ):
                assert str(denied_path) in denials
    finally:
        shutil.rmtree(fake_home, ignore_errors=True)
        temp_probe.unlink(missing_ok=True)


@pytest.mark.skipif(
    not Path("/usr/bin/sandbox-exec").is_file(), reason="requires macOS sandbox-exec"
)
def test_pi_may_write_to_dev_null_and_no_other_device(
    tmp_path, real_sandbox_launcher
):
    # Intent, approved 2026-12-18: "allow /dev/null writes in the evals Pi
    # sandbox, keep every other sandbox rule".
    env = dict(
        os.environ,
        EVAL_HARNESS_NAME="pi",
        PI_CODING_AGENT_DIR=str(tmp_path / "agent"),
    )
    script = "echo x > /dev/null; echo x >> /dev/null; echo x > /dev/zero; true"

    outcome, detail = runner._run_harness(
        ["/bin/sh", "-c", script], env, tmp_path, 10
    )

    assert outcome == "ok", detail
    denials = (tmp_path / "sandbox_denials.txt").read_text()
    assert "/dev/null" not in denials
    assert "/dev/zero" in denials
