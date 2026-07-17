"""Unit U7 tests: pi/qwen-code/goose argv+env assembly, plus the AE4
structural guard that pins the harness-neutrality seam (tasks/ must never
name a harness).

Pure argv/env assembly — no binaries invoked. Version-hook capture is left
to live smoke runs, per the plan.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from config import HARNESSES, ModelEntry
from harnesses import get_adapter, goose, pi, qwen_code

PROXY_URL = "http://127.0.0.1:11435"


def make_entry(tag: str = "qwen2.5-coder:7b") -> ModelEntry:
    return ModelEntry(name="test-model", tag=tag, backend="local")


# ---------------------------------------------------------------------------
# get_adapter resolution
# ---------------------------------------------------------------------------


def test_get_adapter_resolves_qwen_code():
    assert get_adapter("qwen-code") is qwen_code


def test_get_adapter_resolves_goose():
    assert get_adapter("goose") is goose


# ---------------------------------------------------------------------------
# pi.command (closing the gap: no direct unit test existed before)
# ---------------------------------------------------------------------------


def test_pi_command_argv_and_env(monkeypatch):
    monkeypatch.setenv("EVAL_SUITE_MARKER", "keep-me")
    entry = make_entry("qwen2.5-coder:7b")
    argv, env = pi.command("PROMPT", entry, PROXY_URL)

    assert argv == [
        pi.BINARY,
        "--provider", "eval-proxy",
        "--model", "qwen2.5-coder:7b",
        "-p", "PROMPT",
    ]
    # Plain overlay of os.environ: unrelated keys pass through untouched.
    assert env["EVAL_SUITE_MARKER"] == "keep-me"
    assert env == dict(os.environ)


# ---------------------------------------------------------------------------
# qwen_code.command
# ---------------------------------------------------------------------------


def test_qwen_code_command_argv_and_env(monkeypatch):
    monkeypatch.setenv("EVAL_SUITE_MARKER", "keep-me")
    entry = make_entry("qwen2.5-coder:7b")
    argv, env = qwen_code.command("PROMPT", entry, PROXY_URL)

    assert argv == [qwen_code.BINARY, "--yolo", "-p", "PROMPT"]
    assert env["OPENAI_BASE_URL"] == "http://127.0.0.1:11435/v1"
    assert env["OPENAI_API_KEY"] == "ollama"
    assert env["OPENAI_MODEL"] == "qwen2.5-coder:7b"
    # Unrelated os.environ keys pass through the overlay.
    assert env["EVAL_SUITE_MARKER"] == "keep-me"


def test_qwen_code_command_strips_trailing_slash_on_proxy_url(monkeypatch):
    entry = make_entry()
    argv, env = qwen_code.command("PROMPT", entry, "http://127.0.0.1:11435/")
    assert env["OPENAI_BASE_URL"] == "http://127.0.0.1:11435/v1"


def test_qwen_code_has_no_ensure_provider_entry():
    assert not hasattr(qwen_code, "ensure_provider_entry")


# ---------------------------------------------------------------------------
# goose.command
# ---------------------------------------------------------------------------


def test_goose_command_argv_and_env(monkeypatch):
    monkeypatch.setenv("EVAL_SUITE_MARKER", "keep-me")
    entry = make_entry("qwen2.5-coder:7b")
    argv, env = goose.command("PROMPT", entry, PROXY_URL)

    assert argv == [goose.BINARY, "run", "-t", "PROMPT"]
    assert env["GOOSE_PROVIDER"] == "ollama"
    assert env["GOOSE_MODEL"] == "qwen2.5-coder:7b"
    assert env["OLLAMA_HOST"] == PROXY_URL
    # Unrelated os.environ keys pass through the overlay.
    assert env["EVAL_SUITE_MARKER"] == "keep-me"


def test_goose_has_no_ensure_provider_entry():
    assert not hasattr(goose, "ensure_provider_entry")


# ---------------------------------------------------------------------------
# AE4: tasks/ must never reference a harness name (harness-neutrality seam)
# ---------------------------------------------------------------------------

HARNESS_WORDS = {"pi", "qwen", "goose"}
TASKS_DIR = Path(__file__).resolve().parent.parent / "tasks"


def test_tasks_are_harness_neutral():
    offenders = []
    for path in TASKS_DIR.rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(errors="ignore").lower()
        for word in HARNESS_WORDS:
            if re.search(rf"\b{re.escape(word)}\b", text):
                offenders.append((str(path), word))
    assert offenders == [], f"harness names leaked into tasks/: {offenders}"
