"""Intent: every Ollama request carries its registered job name, so Switchboard
can tell who is asking, and work without one is still sent.

Names are typed here from Switchboard's registry (switchboard.toml); the
SWITCHBOARD_CALLER variable is what Nightshift hands a night job.
"""

import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import answer_packs.runner
import cli
import config
import jobnames
import ollamaapi
import resultslog
import runner


@contextmanager
def ollama():
    """A stand-in Ollama on this computer that keeps each request's job name."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def _reply(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.path, self.headers.get("X-Switchboard-Caller")))
            body = json.dumps({"models": [], "message": {"content": "{}"}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = _reply

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", seen
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()


@pytest.mark.parametrize("bench, name", [
    ("tool", "evals-tool/runner"),
    ("speed", "evals-speed/runner"),
    ("classify", "evals-classify/runner"),
])
def test_bench_requests_carry_the_bench_name(monkeypatch, tmp_path, bench, name):
    models = tmp_path / "models.toml"
    with ollama() as (url, seen):
        models.write_text(f'["toy"]\ntag = "toy:latest"\nbackend = "local"\nupstream = "{url}"\n')
        monkeypatch.setattr(cli, "DEFAULT_MODELS_TOML", models)
        monkeypatch.setattr(resultslog, "suite_commit", lambda: "test-commit")
        args = ["bench", bench, "--model", "toy", "--results", str(tmp_path / "out.csv")]
        args += {"speed": ["--sizes", "128"], "classify": ["--mode", "router"]}.get(bench, [])
        cli.main(args)
    assert seen and {sent for _, sent in seen} == {name}


def test_answer_pack_requests_carry_the_night_only_name(monkeypatch, tmp_path):
    (tmp_path / "models.toml").write_text(
        '["toy"]\ntag = "toy:latest"\nbackend = "local"\n'
    )
    pack = tmp_path / "tasks" / "natural_plan_calendar_scheduling" / "data"
    pack.mkdir(parents=True)
    (pack / "cases.jsonl").write_text('{"id": "c1", "prompt": "When?"}\n')
    (pack / "answers.jsonl").write_text('{"id": "c1"}\n')
    monkeypatch.setattr(answer_packs.runner, "ROOT", tmp_path)
    monkeypatch.setattr(answer_packs.runner, "grade", lambda *_: True)
    monkeypatch.setattr(resultslog, "suite_commit", lambda: "test-commit")
    with ollama() as (url, seen):
        monkeypatch.setattr(answer_packs.runner, "DEFAULT_UPSTREAM", url)
        assert answer_packs.runner.run("toy", "natural-plan-calendar-scheduling") == 0
    assert seen == [("/api/tags", "evals-answer-pack/runner"),
                    ("/api/chat", "evals-answer-pack/runner")]


def test_playground_v5_1_requests_carry_its_name():
    packs = config.discover_packs(runner.TASKS_DIR)

    @jobnames.for_pack
    def ask(pack, url):
        ollamaapi.fetch_json(url + "/api/ps")

    with ollama() as (url, seen):
        ask(packs["playground-build-v5.1"].id, url)
    assert seen == [("/api/ps", "evals-playground-build-v5.1/runner")]


def test_hosted_services_get_no_job_name(monkeypatch):
    monkeypatch.setenv("SWITCHBOARD_CALLER", "nightshift-evals-nightly-manifest/runner")
    assert jobnames.headers("https://openrouter.ai/api") == {}
