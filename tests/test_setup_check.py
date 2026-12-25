"""Tests for settings.py, harness binary lookup, setup_check.py, and cli.py check."""

from __future__ import annotations

import os
import stat
import types
from pathlib import Path

import pytest

import cli
import config
import harnesses
import resultslog
import runner
import settings
import setup_check


def _make_executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _make_models_toml(tmp_path: Path) -> Path:
    p = tmp_path / "models.toml"
    p.write_text(
        '["ornith-1.5-9b"]\n'
        'tag = "ornith-1.5:9b"\n'
        'backend = "local"\n'
    )
    return p


def _make_toy_pack(tmp_path: Path) -> Path:
    tasks_dir = tmp_path / "tasks"
    task_dir = tasks_dir / "coding_python" / "create_file"
    task_dir.mkdir(parents=True)
    (tasks_dir / "coding_python" / "pack.toml").write_text(
        'id = "coding-python"\nversion = "2"\n'
    )
    (task_dir / "task.toml").write_text(
        'id = "create_file"\nprompt = "prompt.md"\nartifacts = ["output.txt"]\n'
        "timeout_s = 10\nseeds = []\n"
    )
    (task_dir / "prompt.md").write_text("Write READY to output.txt.")
    (task_dir / "grade.py").write_text(
        'import json; print(json.dumps({"status": "pass", "failure_reason": ""}))\n'
    )
    return tasks_dir


# ---------------------------------------------------------------------------
# settings.py
# ---------------------------------------------------------------------------


def test_settings_missing_file_returns_empty_defaults(tmp_path):
    loaded = settings.load_settings(tmp_path / "missing.toml")
    assert loaded.models == {}
    assert loaded.results_file is None
    assert loaded.programs == {}


def test_settings_loads_models_results_and_programs(tmp_path):
    # Catches silent ignore or mis-parsing of ~/.config/evals/settings.toml.
    cfg = tmp_path / "settings.toml"
    cfg.write_text(
        'results_file = "my-results.csv"\n\n'
        "[programs]\n"
        'pi = "/custom/bin/pi"\n\n'
        '[models."extra-model"]\n'
        'tag = "extra:1b"\n'
        'backend = "local"\n'
        "context_length = 8192\n"
    )
    loaded = settings.load_settings(cfg)
    assert loaded.results_file == settings.REPO_ROOT / "my-results.csv"
    assert loaded.programs == {"pi": "/custom/bin/pi"}
    assert "extra-model" in loaded.models
    assert loaded.models["extra-model"].tag == "extra:1b"
    assert loaded.models["extra-model"].context_length == 8192


def test_settings_malformed_toml_names_file(tmp_path):
    cfg = tmp_path / "settings.toml"
    cfg.write_text("not [valid toml")
    with pytest.raises(config.ConfigError, match=str(cfg)):
        settings.load_settings(cfg)


def test_settings_ignored_by_default_in_tests():
    # Catches personal ~/.config/evals/settings.toml leaking into pytest runs.
    assert settings.DEFAULT_PATH != Path.home() / ".config" / "evals" / "settings.toml"


def test_load_effective_models_merges_settings_overrides(tmp_path):
    base = _make_models_toml(tmp_path)
    extra = {
        "custom": config.ModelEntry(name="custom", tag="custom:1b", backend="local")
    }
    merged = config.load_effective_models(base, extra)
    assert set(merged) == {"ornith-1.5-9b", "custom"}


# ---------------------------------------------------------------------------
# harnesses binary lookup
# ---------------------------------------------------------------------------


def test_resolve_binary_prefers_default_then_path_then_override(tmp_path, monkeypatch):
    # Catches wrong precedence that could swap out an owner's pinned harness.
    default_bin = _make_executable(tmp_path / "default" / "pi")
    path_dir = tmp_path / "path"
    path_bin = _make_executable(path_dir / "pi")
    override_bin = _make_executable(tmp_path / "override" / "pi")
    monkeypatch.setenv("PATH", str(path_dir))

    # Present folder beats PATH.
    assert harnesses.find_binary("pi", str(default_bin), "pi") == str(default_bin)
    # Missing present folder falls back to PATH.
    assert (
        harnesses.find_binary("pi", str(tmp_path / "missing" / "pi"), "pi")
        == str(path_bin)
    )
    # Missing both returns None.
    assert (
        harnesses.find_binary("pi", str(tmp_path / "missing" / "pi"), "nonexistent-tool")
        is None
    )
    # settings.toml [programs] override wins over present folder and PATH.
    cfg = tmp_path / "settings.toml"
    cfg.write_text(f'[programs]\npi = "{override_bin}"\n')
    monkeypatch.setattr(settings, "DEFAULT_PATH", cfg)
    assert harnesses.find_binary("pi", str(default_bin), "pi") == str(override_bin)


# ---------------------------------------------------------------------------
# setup_check.py & cli.py check
# ---------------------------------------------------------------------------


def test_check_prints_six_lines_with_fixes_when_missing(tmp_path, monkeypatch, capsys):
    # Catches missing check lines or omitted fixing commands on a clean Mac.
    monkeypatch.setattr(cli, "DEFAULT_MODELS_TOML", _make_models_toml(tmp_path))
    monkeypatch.setattr(runner, "PROXY_UPSTREAM", "http://127.0.0.1:9")
    monkeypatch.setattr(harnesses, "resolve_for_harness", lambda name: None)
    monkeypatch.setattr(setup_check, "_ollama_binary", lambda: None)
    monkeypatch.setattr(setup_check.grading, "pytest_interpreter", lambda: None)
    monkeypatch.setattr(
        setup_check,
        "check_browser",
        lambda required=False: setup_check.CheckResult(
            "browser",
            False,
            "playwright not installed",
            fix="uv sync --inexact --extra browser && uv run playwright install chromium",
            required=required,
        ),
    )

    rc = cli.main(["check"])
    assert rc == 1
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 6
    names = [line.split()[1] for line in lines]
    assert names == ["python", "ollama", "model", "agent", "test", "browser"]
    # Every missing item shows a fix command.
    for line in lines:
        if line.startswith("missing"):
            assert "fix: " in line
    assert "brew install --cask ollama" in "\n".join(lines)
    assert "npm install -g @earendil-works/pi-coding-agent" in "\n".join(lines)
    # Without --inexact, one fix command uninstalls what the other installed.
    assert "uv sync --inexact --extra test" in "\n".join(lines)
    assert "uv run playwright install chromium" in "\n".join(lines)


def test_check_exits_0_when_required_items_ok_and_checks_pack_requirements(
    tmp_path, monkeypatch, capsys
):
    models_toml = _make_models_toml(tmp_path)
    monkeypatch.setattr(cli, "DEFAULT_MODELS_TOML", models_toml)
    monkeypatch.setattr(runner, "PROXY_UPSTREAM", "http://127.0.0.1:11434")
    monkeypatch.setattr(
        setup_check,
        "_probe_ollama_tags",
        lambda upstream, headers=None: (True, {"ornith-1.5:9b": "abc"}, ""),
    )
    monkeypatch.setattr(harnesses, "resolve_for_harness", lambda name: "/usr/bin/pi")
    monkeypatch.setattr(setup_check.grading, "pytest_interpreter", lambda: None)
    monkeypatch.setattr(
        setup_check,
        "check_browser",
        lambda required=False: setup_check.CheckResult(
            "browser",
            False,
            "playwright not installed",
            fix="uv sync --inexact --extra browser && uv run playwright install chromium",
            required=required,
        ),
    )

    # Without --pack, missing optional test tool / browser still print fixes but exit 0.
    assert cli.main(["check"]) == 0
    out = capsys.readouterr().out
    assert "missing" in out and "fix: uv sync --inexact --extra test" in out

    # With --pack coding-python, pytest is required -> exit 1.
    assert cli.main(["check", "--pack", "coding-python"]) == 1
    capsys.readouterr()

    # With --pack web-build, browser is required -> exit 1.
    assert cli.main(["check", "--pack", "web-build"]) == 1
    capsys.readouterr()


# ---------------------------------------------------------------------------
# runner.run preflight vs mid-run fault
# ---------------------------------------------------------------------------


def test_run_preflight_stops_before_agent_and_saves_no_row(
    tmp_path, monkeypatch, capsys, real_preflight
):
    # Catches `run` launching the agent or writing an error row when Ollama is down.
    models_toml = _make_models_toml(tmp_path)
    tasks_dir = _make_toy_pack(tmp_path)
    results_csv = tmp_path / "results.csv"
    monkeypatch.setattr(runner, "PROXY_UPSTREAM", "http://127.0.0.1:9")
    monkeypatch.setattr(setup_check, "_ollama_binary", lambda: "/usr/local/bin/ollama")
    called = {"proxy": 0}

    class FailProxy:
        def __init__(self, *args, **kwargs):
            called["proxy"] += 1

    monkeypatch.setattr(runner, "LoggingProxy", FailProxy)

    rc = runner.run(
        models=["ornith-1.5-9b"],
        harnesses=["pi"],
        pack="coding-python",
        task="create_file",
        models_toml=models_toml,
        tasks_dir=tasks_dir,
        results_path=results_csv,
    )

    assert rc == 1
    assert called["proxy"] == 0
    assert not results_csv.exists()
    err = capsys.readouterr().err
    assert "ollama" in err
    assert "open -a Ollama" in err


def test_run_preflight_passes_and_midrun_fault_saves_error_row(
    tmp_path, monkeypatch, real_preflight
):
    # Catches preflight accidentally suppressing error rows for mid-run faults.
    models_toml = _make_models_toml(tmp_path)
    tasks_dir = _make_toy_pack(tmp_path)
    results_csv = tmp_path / "results.csv"
    monkeypatch.setattr(
        setup_check,
        "_probe_ollama_tags",
        lambda upstream, headers=None: (True, {"ornith-1.5:9b": "abc"}, ""),
    )
    monkeypatch.setattr(harnesses, "resolve_for_harness", lambda name: "/usr/bin/pi")

    def boom_adapter(name):
        return types.SimpleNamespace(
            command=lambda prompt, entry, url: (_ for _ in ()).throw(RuntimeError("midrun boom")),
            version=lambda: "1.0",
        )

    monkeypatch.setattr(runner, "get_adapter", boom_adapter)

    class StubProxy:
        def __init__(self, *args, **kwargs):
            self.metrics = types.SimpleNamespace(
                reset=lambda: None,
                snapshot=lambda: {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0},
            )
            self.applied_max_tokens = set()
            self.sent_temperatures = []

        def start(self):
            pass

        def stop(self):
            pass

    monkeypatch.setattr(runner, "LoggingProxy", StubProxy)

    rc = runner.run(
        models=["ornith-1.5-9b"],
        harnesses=["pi"],
        pack="coding-python",
        task="create_file",
        models_toml=models_toml,
        tasks_dir=tasks_dir,
        results_path=results_csv,
    )

    assert rc == 0
    rows = resultslog.read(results_csv)
    assert len(rows) == 1
    assert rows[0]["status"] == "error"
    assert "midrun boom" in rows[0]["failure_reason"]
