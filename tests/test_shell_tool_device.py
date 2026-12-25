"""Device tests: what a real harness does inside the eval sandbox.

Intent: Claude Code and Qwen-Code can run commands in eval runs. Both shell
tools once failed before running anything, which would score against the model.

Intent: a Qwen-Code run loads nothing from this Mac's own Qwen-Code setup and
makes no model calls beyond the task's own. Runs once carried personal language
rules, memories and skills, and a background memory agent added calls.

The installed CLI, the runner, proxy and sandbox are real. A scripted server
stands where Ollama would and only asks the harness to run `sh probe.sh`.
"""

import json
import re
import socket
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import resultslog
import runner
from harnesses import claude_code, qwen_code

# Each CLI's shell tool, with the arguments it requires.
SHELL_CALLS = {
    "Bash": {"command": "sh probe.sh"},
    "run_shell_command": {"command": "sh probe.sh", "is_background": False},
}


class ScriptedModel(BaseHTTPRequestHandler):
    """Ollama's native chat: call the shell tool once, then say "done".

    The runner's proxy translates both CLIs' requests into this one format.
    server.chats keeps every request; server.answer_in_words skips the first
    tool call, which is when Qwen-Code starts its memory agent.
    """

    def log_message(self, *args):
        pass

    def reply(self, payload):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write((json.dumps(payload) + "\n").encode())

    def do_HEAD(self):
        self.reply({})

    def do_GET(self):
        self.reply({"models": []})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path != "/api/chat":
            self.reply({"capabilities": ["completion", "tools"], "details": {}})
            return
        self.server.chats.append(body)
        words_only = self.server.answer_in_words and len(self.server.chats) == 1
        offered = {t["function"]["name"] for t in body.get("tools") or []}
        answered = any(m.get("role") == "tool" for m in body["messages"])
        message = {"role": "assistant", "content": "done"}
        shell = offered & SHELL_CALLS.keys()
        if shell and not answered and not words_only:
            name = shell.pop()
            call = {"name": name, "arguments": SHELL_CALLS[name]}
            message = {"role": "assistant", "tool_calls": [{"function": call}]}
        self.reply(
            {
                "model": body["model"],
                "message": message,
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 1,
                "eval_count": 1,
            }
        )


def shell_pack(root: Path) -> Path:
    """One task that passes only if probe.sh actually ran."""
    task = root / "shell_pack" / "shell"
    task.mkdir(parents=True)
    (root / "shell_pack" / "pack.toml").write_text('id = "shell-pack"\nversion = "1"\n')
    (task / "task.toml").write_text(
        'id = "shell"\nprompt = "prompt.md"\nartifacts = ["ran.txt"]\n'
        'timeout_s = 60\nseeds = ["probe.sh"]\n'
    )
    (task / "prompt.md").write_text("Run `sh probe.sh`.")
    # The model is sent what the command prints, so it would see these variables.
    (task / "probe.sh").write_text("echo ran > ran.txt\nenv | grep ^PERSONAL_\ntrue\n")
    (task / "grade.py").write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "ran = (Path(sys.argv[1]) / 'ran.txt').is_file()\n"
        "print(json.dumps({'status': 'pass' if ran else 'fail',\n"
        "                  'failure_reason': '' if ran else 'no_artifact'}))\n"
    )
    return root


def personal_setup(home: Path) -> None:
    """Every place Qwen-Code looks for a person's own files, each one marked."""
    skill = "---\nname: {0}\ndescription: personal-{0}\n---\npersonal-{0}\n"
    files = {
        # Qwen-Code rewrites a language file that lacks this first line.
        ".qwen/output-language.md": "<!-- qwen-code:llm-output-language: English -->\n"
        "personal-language\n",
        ".qwen/QWEN.md": "personal-instructions\n",
        ".qwen/memories/MEMORY.md": "- personal-memory\n",
        ".qwen/skills/own-skill/SKILL.md": skill.format("own-skill"),
        ".qwen/agents/own-agent.md": skill.format("own-agent"),
        ".qwen/settings.json": '{"$version": 4, "env": {"PERSONAL_A": "personal-settings"}}',
        ".agents/skills/shared-skill/SKILL.md": skill.format("shared-skill"),
        ".env": "PERSONAL_B=personal-variable\n",
    }
    for name, text in files.items():
        path = home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def run_scripted(harness_name, adapter, tmp_path, monkeypatch, answer_in_words=False):
    """Run the shell task once; return its results row and every model request."""
    if not Path(adapter.BINARY).is_file():
        pytest.skip(f"{harness_name} is not installed")
    # Neither CLI may read or write this machine's own settings.
    home = tmp_path / "home"
    home.mkdir()
    personal_setup(home)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel)
    server.chats, server.answer_in_words = [], answer_in_words
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(
        runner, "PROXY_UPSTREAM", f"http://127.0.0.1:{server.server_port}"
    )
    # The suite's usual proxy port may be in use by another test or a live eval.
    with socket.create_server(("127.0.0.1", 0)) as unused:
        monkeypatch.setattr(runner, "PROXY_PORT", unused.getsockname()[1])
    models = tmp_path / "models.toml"
    models.write_text('["scripted"]\ntag = "scripted:latest"\nbackend = "local"\n')
    results = tmp_path / "results.csv"
    try:
        runner.run(
            ["scripted"],
            [harness_name],
            "shell-pack",
            models_toml=models,
            tasks_dir=shell_pack(tmp_path / "tasks"),
            results_path=results,
        )
    finally:
        server.shutdown()
        server.server_close()
    return resultslog.read(results)[0], server.chats


needs_sandbox = pytest.mark.skipif(
    not Path("/usr/bin/sandbox-exec").is_file(), reason="requires macOS sandbox-exec"
)


@needs_sandbox
@pytest.mark.parametrize(
    "harness_name,adapter", [("claude-code", claude_code), ("qwen-code", qwen_code)]
)
def test_shell_tool_runs_a_command_in_the_sandbox(
    harness_name, adapter, tmp_path, monkeypatch, real_sandbox_launcher
):
    row, _ = run_scripted(harness_name, adapter, tmp_path, monkeypatch)
    assert row["status"] == "pass", row["notes"]


@needs_sandbox
def test_qwen_code_sends_the_model_nothing_personal(
    tmp_path, monkeypatch, real_sandbox_launcher
):
    monkeypatch.setenv("QWEN_HOME", str(tmp_path / "home" / ".qwen"))
    _, chats = run_scripted("qwen-code", qwen_code, tmp_path, monkeypatch)
    # The second request carries what the command printed.
    assert len(chats) == 2
    leaked = re.findall(r"personal-[a-z]+(?:-[a-z]+)?", json.dumps(chats))
    assert sorted(set(leaked)) == []


@needs_sandbox
def test_qwen_code_starts_no_memory_agent(tmp_path, monkeypatch, real_sandbox_launcher):
    _, chats = run_scripted(
        "qwen-code", qwen_code, tmp_path, monkeypatch, answer_in_words=True
    )
    assert len(chats) == 1, [c["messages"][-1]["content"][:200] for c in chats[1:]]
