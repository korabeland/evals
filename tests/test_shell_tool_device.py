"""Device test: a real harness's own shell tool starts inside the eval sandbox.

Intent: Claude Code and Qwen-Code can run commands in eval runs. Both shell
tools once failed before running anything, which would score against the model.

The installed CLI, the runner, proxy and sandbox are real. A scripted server
stands where Ollama would and only asks the harness to run `sh probe.sh`.
"""

import json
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
        offered = {t["function"]["name"] for t in body.get("tools") or []}
        answered = any(m.get("role") == "tool" for m in body["messages"])
        message = {"role": "assistant", "content": "done"}
        shell = offered & SHELL_CALLS.keys()
        if shell and not answered:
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
    (task / "probe.sh").write_text("echo ran > ran.txt\n")
    (task / "grade.py").write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "ran = (Path(sys.argv[1]) / 'ran.txt').is_file()\n"
        "print(json.dumps({'status': 'pass' if ran else 'fail',\n"
        "                  'failure_reason': '' if ran else 'no_artifact'}))\n"
    )
    return root


@pytest.mark.skipif(
    not Path("/usr/bin/sandbox-exec").is_file(), reason="requires macOS sandbox-exec"
)
@pytest.mark.parametrize(
    "harness_name,adapter", [("claude-code", claude_code), ("qwen-code", qwen_code)]
)
def test_shell_tool_runs_a_command_in_the_sandbox(
    harness_name, adapter, tmp_path, monkeypatch, real_sandbox_launcher
):
    if not Path(adapter.BINARY).is_file():
        pytest.skip(f"{harness_name} is not installed")
    # Neither CLI may read or write this machine's own settings.
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(
        runner, "PROXY_UPSTREAM", f"http://127.0.0.1:{server.server_port}"
    )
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

    row = resultslog.read(results)[0]
    assert row["status"] == "pass", row["notes"]
