"""Tests for the harness adapters: pi/qwen-code/goose argv+env assembly.

Pure argv/env assembly — no binaries invoked. Version-hook capture is left
to live smoke runs.
"""

from __future__ import annotations

import os
import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from config import HARNESSES, ModelEntry
from harnesses import claude_code, get_adapter, goose, mini_swe_agent, pi, qwen_code

PROXY_URL = "http://127.0.0.1:18435"


def make_entry(tag: str = "qwen2.5-coder:7b") -> ModelEntry:
    return ModelEntry(name="test-model", tag=tag, backend="local")


# ---------------------------------------------------------------------------
# get_adapter resolution
# ---------------------------------------------------------------------------


def test_get_adapter_resolves_qwen_code():
    assert get_adapter("qwen-code") is qwen_code


def test_mini_adapter_overrides_inherited_retry_limit(monkeypatch):
    monkeypatch.setenv("MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT", "10")
    argv, env = mini_swe_agent.command("prompt", make_entry("fake"), PROXY_URL)
    assert argv[1].endswith("harnesses/mini_entry.py")
    assert env["MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT"] == "1"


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


def test_pi_condition_marks_cap_and_new_protocol():
    uncapped = make_entry("m")
    capped = ModelEntry(name="m", tag="m", backend="local", max_tokens=49152)
    assert pi.condition(uncapped).endswith("protocol=4")
    assert pi.condition(uncapped) != pi.condition(capped)


@pytest.mark.parametrize("filename", pi.CONTEXT_FILENAMES)
@pytest.mark.parametrize("location", ["runtime", "ancestor", "workspace"])
def test_pi_stray_context_scan_covers_all_names_and_locations(
    tmp_path, monkeypatch, filename, location
):
    ws = tmp_path / "workspace" / "task"
    ws.mkdir(parents=True)
    runtime = tmp_path / "runtime" / "pi"
    runtime.mkdir(parents=True)
    monkeypatch.setattr(pi, "AGENT_DIR", runtime)
    monkeypatch.setattr(pi, "MODELS_JSON", runtime / "models.json")

    folder = {
        "runtime": runtime,
        "ancestor": ws.parent,
        "workspace": ws,
    }[location]
    context_file = folder / filename
    context_file.write_text("external context")

    found = pi.stray_context_files(ws)
    assert any(path.samefile(context_file) for path in found)


def test_pi_reply_cap_reaches_fake_native_server(tmp_path, monkeypatch):
    """Exercise installed Pi through the real proxy, with no Ollama process."""
    if not shutil.which(pi.BINARY):
        pytest.skip("installed Pi binary is unavailable")

    captured = []

    class Engine(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            captured.append(
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            )
            body = json.dumps(
                {
                    "model": "fake",
                    "created_at": "2026-10-24T00:00:00Z",
                    "message": {"role": "assistant", "content": "OK"},
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 10,
                    "eval_count": 1,
                    "total_duration": 1000000,
                    "eval_duration": 1000000,
                }
            ).encode() + b"\n"
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    from proxy import LoggingProxy

    engine = ThreadingHTTPServer(("127.0.0.1", 0), Engine)
    engine_thread = threading.Thread(target=engine.serve_forever, daemon=True)
    engine_thread.start()
    proxy = LoggingProxy(f"http://127.0.0.1:{engine.server_port}", 0)
    proxy.request_settings = {"max_tokens": 49152}
    proxy.native_settings = True
    proxy.start()
    monkeypatch.setattr(pi, "MODELS_JSON", tmp_path / "agent" / "models.json")
    monkeypatch.setattr(pi, "_ensured", set())
    entry = ModelEntry(name="capped", tag="capped", backend="local", max_tokens=49152)
    try:
        url = f"http://127.0.0.1:{proxy._server.server_address[1]}"
        pi.prepare(entry, url)
        argv, env = pi.command("Reply OK.", entry, url)
        env["PI_OFFLINE"] = "1"
        result = subprocess.run(
            argv, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30
        )
        assert result.returncode == 0, result.stderr
        assert captured
        assert captured[0]["options"]["num_predict"] == 49152
    finally:
        proxy.stop()
        engine.shutdown()
        engine.server_close()
        engine_thread.join(2)


# ---------------------------------------------------------------------------
# qwen_code.command
# ---------------------------------------------------------------------------


def test_qwen_code_command_argv_and_env(monkeypatch):
    monkeypatch.setenv("EVAL_SUITE_MARKER", "keep-me")
    entry = make_entry("qwen2.5-coder:7b")
    argv, env = qwen_code.command("PROMPT", entry, PROXY_URL)

    assert argv == [qwen_code.BINARY, "--yolo", "-p", "PROMPT"]
    assert env["OPENAI_BASE_URL"] == "http://127.0.0.1:18435/v1"
    assert env["OPENAI_API_KEY"] == "ollama"
    assert env["OPENAI_MODEL"] == "qwen2.5-coder:7b"
    # Unrelated os.environ keys pass through the overlay.
    assert env["EVAL_SUITE_MARKER"] == "keep-me"


def test_qwen_code_command_strips_trailing_slash_on_proxy_url(monkeypatch):
    entry = make_entry()
    argv, env = qwen_code.command("PROMPT", entry, "http://127.0.0.1:18435/")
    assert env["OPENAI_BASE_URL"] == "http://127.0.0.1:18435/v1"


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
# pi.command with an aid: exactly one aid source switched back on
# ---------------------------------------------------------------------------


def test_pi_command_without_aid_is_unchanged_by_aid_support():
    entry = make_entry("m")
    assert pi.command("P", entry, PROXY_URL) == pi.command("P", entry, PROXY_URL, aid=None)
    assert "--no-context-files" in pi.command("P", entry, PROXY_URL)[0]


def test_pi_context_aid_lifts_only_the_context_flag(tmp_path):
    entry = make_entry("m")
    plain, _ = pi.command("P", entry, PROXY_URL)
    aided, _ = pi.command("P", entry, PROXY_URL, aid=("context", tmp_path / "AGENTS.md"))
    assert [a for a in plain if a not in aided] == ["--no-context-files"]
    assert [a for a in aided if a not in plain] == []
    for flag in ("--no-skills", "--no-extensions", "--no-prompt-templates", "--no-approve"):
        assert flag in aided


def test_pi_skill_aid_adds_one_skill_path_and_keeps_no_skills(tmp_path):
    entry = make_entry("m")
    plain, _ = pi.command("P", entry, PROXY_URL)
    aided, _ = pi.command("P", entry, PROXY_URL, aid=("skill", tmp_path / "py-skill"))
    assert [a for a in aided if a not in plain] == ["--skill", str(tmp_path / "py-skill")]
    assert "--no-skills" in aided and "--no-context-files" in aided


def test_pi_loads_only_the_staged_aid(tmp_path, monkeypatch):
    """Real Pi against a fake model server: each aid's text reaches the
    request, and only that aid's."""
    if not shutil.which(pi.BINARY):
        pytest.skip("installed Pi binary is unavailable")
    import aid as aid_mod
    from proxy import LoggingProxy

    captured = []

    class Engine(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            captured.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps({
                "model": "fake", "created_at": "2026-10-24T00:00:00Z",
                "message": {"role": "assistant", "content": "OK"}, "done": True,
                "done_reason": "stop", "prompt_eval_count": 10, "eval_count": 1,
                "total_duration": 1000000, "eval_duration": 1000000,
            }).encode() + b"\n"
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    engine = ThreadingHTTPServer(("127.0.0.1", 0), Engine)
    threading.Thread(target=engine.serve_forever, daemon=True).start()
    proxy = LoggingProxy(f"http://127.0.0.1:{engine.server_port}", 0)
    proxy.request_settings = {"max_tokens": 49152}
    proxy.native_settings = True
    proxy.start()
    monkeypatch.setattr(pi, "MODELS_JSON", tmp_path / "agent" / "models.json")
    monkeypatch.setattr(pi, "_ensured", set())
    entry = ModelEntry(name="m", tag="m", backend="local", max_tokens=49152)
    aids_dir = tmp_path / "aids"
    (aids_dir / "ctx").mkdir(parents=True)
    (aids_dir / "ctx" / "AGENTS.md").write_text("AID_CONTEXT_MARKER")
    (aids_dir / "skl").mkdir()
    (aids_dir / "skl" / "SKILL.md").write_text(
        "---\nname: skl\ndescription: AID_SKILL_MARKER\n---\nbody\n"
    )

    def run_once(aid_name):
        ws = tmp_path / f"ws-{aid_name}"
        ws.mkdir()
        (ws / ".pi").mkdir()  # project-local material Pi must still ignore
        url = f"http://127.0.0.1:{proxy._server.server_address[1]}"
        pi.prepare(entry, url)
        aid = aid_mod.resolve(aid_name, aids_dir)
        staged = aid_mod.stage(aid, ws)
        argv, env = pi.command("Reply OK.", entry, url, aid=(aid.kind, staged))
        env["PI_OFFLINE"] = "1"
        captured.clear()
        try:
            done = subprocess.run(argv, cwd=ws, env=env, capture_output=True, text=True, timeout=60)
        finally:
            aid_mod.unstage(ws, aid)
        assert done.returncode == 0, done.stderr
        return json.dumps(captured[0])

    try:
        ctx = run_once("ctx")
        assert "AID_CONTEXT_MARKER" in ctx and "AID_SKILL_MARKER" not in ctx
        skl = run_once("skl")
        assert "AID_SKILL_MARKER" in skl and "AID_CONTEXT_MARKER" not in skl
        # With the context flag lifted Pi would also load a stray CLAUDE.md,
        # so the runner refuses to start when this check finds one.
        ws = tmp_path / "ws-ctx"
        assert pi.stray_context_files(ws) == []
        (ws / "CLAUDE.md").write_text("x")
        found = pi.stray_context_files(ws)
        assert any(path.samefile(ws / "CLAUDE.md") for path in found)
    finally:
        proxy.stop()
        engine.shutdown()
        engine.server_close()
