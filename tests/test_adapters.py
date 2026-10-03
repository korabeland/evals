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
from harnesses import claude_code, get_adapter, goose, pi, qwen_code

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


def test_get_adapter_resolves_claude_code():
    assert get_adapter("claude-code") is claude_code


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
        "--no-context-files", "--no-skills", "--no-extensions", "--no-session",
        "--no-prompt-templates", "--offline", "--no-approve",
        "--tools", "read,write,edit,bash", "--thinking", "medium", "--mode", "json",
        "-p", "PROMPT",
    ]
    # Plain overlay of os.environ: unrelated keys pass through untouched.
    assert env["EVAL_SUITE_MARKER"] == "keep-me"
    assert env["PI_CODING_AGENT_DIR"] == str(pi.MODELS_JSON.parent)
    assert env["PI_TELEMETRY"] == "0"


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
# claude_code.command
# ---------------------------------------------------------------------------


def test_claude_code_command_argv_and_env(monkeypatch):
    monkeypatch.setenv("EVAL_SUITE_MARKER", "keep-me")
    entry = make_entry("qwen2.5-coder:7b")
    argv, env = claude_code.command("PROMPT", entry, PROXY_URL)

    assert argv == [
        claude_code.BINARY,
        "-p", "PROMPT",
        "--allowedTools", "Write,Edit,Read,Bash,Glob,Grep",
        "--strict-mcp-config",
    ]
    assert env["ANTHROPIC_BASE_URL"] == PROXY_URL  # passed as-is, no path appended
    assert env["ANTHROPIC_AUTH_TOKEN"] == "ollama"
    assert env["ANTHROPIC_MODEL"] == "qwen2.5-coder:7b"
    assert env["CLAUDE_CONFIG_DIR"] == str(claude_code.CLAUDE_CONFIG_DIR)
    # Unrelated os.environ keys pass through the overlay.
    assert env["EVAL_SUITE_MARKER"] == "keep-me"


def test_claude_code_command_scrubs_leaked_api_key(monkeypatch):
    # A real ANTHROPIC_API_KEY leaking into the child env would let Claude
    # Code authenticate against the hosted Anthropic API instead of the
    # local proxy — silently benchmarking a frontier model. Must be absent
    # from the returned env, not just left unused.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-real-secret-key")
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    monkeypatch.setenv("CLAUDE_CODE_USE_VERTEX", "1")
    entry = make_entry("qwen2.5-coder:7b")
    argv, env = claude_code.command("PROMPT", entry, PROXY_URL)

    assert "ANTHROPIC_API_KEY" not in env
    assert "CLAUDE_CODE_USE_BEDROCK" not in env
    assert "CLAUDE_CODE_USE_VERTEX" not in env


def test_claude_code_has_no_ensure_provider_entry():
    assert not hasattr(claude_code, "ensure_provider_entry")


# ---------------------------------------------------------------------------
# AE4: tasks/ must never reference a harness name (harness-neutrality seam)
# ---------------------------------------------------------------------------

HARNESS_WORDS = {"pi", "qwen", "goose", "claude", "opencode", "mini-swe-agent"}
TASKS_DIR = Path(__file__).resolve().parent.parent / "tasks"


def test_tasks_are_harness_neutral():
    offenders = []
    for path in TASKS_DIR.rglob("*"):
        if not path.is_file():
            continue
        # Only authored task content is in scope. Compiled caches embed their
        # own absolute build path, so a checkout living under a directory
        # named after a harness (e.g. ~/.claude/worktrees/...) would trip this
        # guard on bytecode rather than on anything anyone wrote.
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        text = path.read_text(errors="ignore").lower()
        for word in HARNESS_WORDS:
            if re.search(rf"\b{re.escape(word)}\b", text):
                offenders.append((str(path), word))
    assert offenders == [], f"harness names leaked into tasks/: {offenders}"
