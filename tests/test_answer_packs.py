"""Offline proof checks for the two fixed direct-answer packs."""

import json
import collections
import csv
import io
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from answer_packs.grading import ifbench_grade, natural_plan_grade, natural_plan_parse
from answer_packs import PACKS, runner
from answer_packs.vendor.ifbench.instructions_registry import INSTRUCTION_DICT
import cli
import config
import report
import settings

ROOT = Path(__file__).resolve().parents[1]

# /api/show on Ollama 0.40.25 for muse-glimmer-1.5:30b-nvfp4-64k, which has no "off".
GLIMMER_SHOW = {
    "capabilities": ["completion", "vision", "tools", "thinking"],
    "thinking": {"values": ["low", "medium", "high", "xhigh"], "default": "xhigh"},
}


def _rows(pack: str) -> tuple[list[dict], dict[str, dict]]:
    path = ROOT / "tasks" / pack / "data"
    cases = [json.loads(line) for line in (path / "cases.jsonl").read_text().splitlines()]
    answers = [json.loads(line) for line in (path / "answers.jsonl").read_text().splitlines()]
    return cases, {row["id"]: row for row in answers}


def test_ifbench_sample_loads_and_grades_perfect_and_wrong_responses():
    cases, answers = _rows("ifbench")
    assert len(cases) == len(answers) == 100
    case = next(row for row in cases if row["id"] == "ifbench-017")
    expected = answers[case["id"]]
    perfect = "There are 2 items and 4 parts."
    result = ifbench_grade(expected, perfect)
    assert result["strict_prompt_pass"] is True
    assert result["loose_prompt_pass"] is True
    assert result["strict_constraints"] == [True]
    assert result["loose_constraints"] == [True]
    without_numbers = ifbench_grade(expected, "There are items and parts.")
    assert not without_numbers["strict_prompt_pass"]
    assert not without_numbers["loose_prompt_pass"]
    wrong = "There are several items and parts."
    assert ifbench_grade(expected, wrong)["strict_prompt_pass"] is False


def test_each_required_constraint_removal_lowers_sampled_strict_and_loose_scores():
    cases, answers = _rows("ifbench")
    sampled_ids = {case["id"] for case in cases}
    responses = {
        "ifbench-127": "* Analysis\n  - evidence\n* Findings\n  - patterns and data",
        "ifbench-128": "* Analysis\n  - evidence\n* Findings\n  - patterns and data",
        "ifbench-135": (
            "* Analysis\n  - patterns systems evidence data results models research methods measures trends\n"
            "* Findings\n  - outcomes changes analysis findings reports systems methods models"
        ),
    }
    stop_word_violation = (
        "* The and of to in for on at by from with as is are was were be been this that these\n"
        "  - the and of to in for on at by from with as is are was were be been this that those\n"
        "* The and of to in for on at by from with as is are was were be been this that these\n"
        "  - the and of to in for on at by from with as is are was were be been this that those"
    )
    for case_id, valid in responses.items():
        assert case_id in sampled_ids
        expected = answers[case_id]
        baseline = ifbench_grade(expected, valid)
        assert baseline["strict_prompt_pass"] and baseline["loose_prompt_pass"], case_id
        no_parent_markers = ifbench_grade(expected, valid.replace("*", ""))
        assert not no_parent_markers["strict_prompt_pass"] and not no_parent_markers["loose_prompt_pass"], case_id
        if case_id == "ifbench-128":
            invalid_responses = (
                "Area is width * height - overlap.",
                "**Cost-benefit analysis**",
                "* **Cost-benefit analysis**",
                " * Setup\n\nSecond section:\n* Integral\n - Sum the intervals",
                "*- Integrability\n *- Finite discontinuities",
                " * Unfinished\n* Finished\n - Detail",
                "**- Heading**\n - Detail",
            )
            for invalid in invalid_responses:
                result = ifbench_grade(expected, invalid)
                assert not result["strict_prompt_pass"] and not result["loose_prompt_pass"]
            valid_nested = ifbench_grade(expected, "* Analysis\n  - evidence")
            assert valid_nested["strict_prompt_pass"] and valid_nested["loose_prompt_pass"]
        if case_id == "ifbench-135":
            stop_words_removed = ifbench_grade(expected, stop_word_violation)
            assert stop_words_removed["strict_constraints"] == [True, False]
            assert stop_words_removed["loose_constraints"] == [True, False]


def test_natural_plan_sample_loads_and_grades_perfect_wrong_and_time_spellings():
    cases, answers = _rows("natural_plan_calendar_scheduling")
    assert len(cases) == len(answers) == 100
    case = next(row for row in cases if row["id"] == "calendar-995")
    expected = answers[case["id"]]
    golden = expected["golden_plan"]
    assert natural_plan_grade(expected, golden)
    assert natural_plan_grade({"golden_plan": "Monday, 09:00 - 10:00"}, "Monday, 9:00 - 10:00")
    assert natural_plan_grade({"golden_plan": "Monday, 09:00 - 10:00"}, "Monday,  09:00   -   10:00  ")
    assert natural_plan_grade({"golden_plan": "Monday, 09:00 - 10:00"}, "Monday, 09:00 – 10:00")
    assert not natural_plan_grade({"golden_plan": "Monday, 13:00 - 14:00"}, "Monday, 13:15 - 14:00")
    for conflicting in (
        "Monday, 9:00 – 10:00 PM",
        "Monday, 9:00 - 10:00 p.m.",
        "Monday, 9:00 PM - 10:00",
        "Monday, 9:00 - 10:00 PM\nMonday, 9:00 - 10:00",
    ):
        response = golden.replace("Monday, 9:00 - 10:00", conflicting)
        assert not natural_plan_grade(expected, response)
    assert not natural_plan_grade({"golden_plan": "Monday, 09:00 - 10:00"}, "Monday, 9:00 - 23:30")
    assert not natural_plan_grade({"golden_plan": "Monday, 13:00 - 14:00"}, "Monday,\n13:00 - 14:00")
    assert not natural_plan_grade({"golden_plan": "Monday, 13:00 - 14:00"}, "Monday, 13:00\n- 14:00")
    assert collections.Counter(case["stratum"] for case in cases) == {
        "num_days=1": 50,
        "num_days=5": 50,
    }
    assert all(answers[case["id"]]["golden_plan"] not in case["prompt"] for case in cases)


def test_every_natural_plan_prompt_states_the_answer_layout_without_an_answer():
    """Intent: version 2 prompts show the layout the grader needs, never a time."""
    cases, _ = _rows("natural_plan_calendar_scheduling")
    layout = "Here is the proposed time: Weekday, HH:MM - HH:MM"
    for case in cases:
        assert layout in case["prompt"], case["id"]
        # A reply that only echoes the layout must not pass as a time.
        assert natural_plan_parse(case["prompt"].splitlines()[-2]) == ("", -1, -1), case["id"]
    filled = layout.replace("Weekday", "Friday").replace("HH:MM - HH:MM", "09:30 - 10:00")
    assert natural_plan_grade({"golden_plan": "Friday, 09:30 - 10:00"}, filled)


def test_every_sampled_ifbench_constraint_has_a_pinned_verifier():
    _, answers = _rows("ifbench")
    identifiers = {
        instruction_id
        for expected in answers.values()
        for instruction_id in expected["instruction_id_list"]
    }
    assert identifiers <= INSTRUCTION_DICT.keys()


def test_ifbench_grading_is_repeatable_for_the_fixed_sample():
    cases, answers = _rows("ifbench")
    for case in cases:
        expected = answers[case["id"]]
        first = ifbench_grade(expected, "A fixed response with a stable shape.")
        second = ifbench_grade(expected, "A fixed response with a stable shape.")
        assert first == second, case["id"]


def test_direct_adapter_sends_only_the_prompt_to_local_ollama(monkeypatch):
    calls = []

    def fake_post(url, payload, timeout):
        calls.append((url, payload, timeout))
        return {"message": {"content": "answer"}, "prompt_eval_count": 2, "eval_count": 1}

    monkeypatch.setattr(runner.ollamaapi, "post_json_direct", fake_post)
    entry = config.ModelEntry(name="local-test", tag="fixture", backend="local",
                              upstream="http://remote.invalid:9999")
    response, elapsed, prompt_tokens, completion_tokens = runner._response(entry, "Only this prompt.", None)
    assert response == "answer"
    assert "think" not in calls[0][1]
    assert calls[0][0] == "http://127.0.0.1:11434/api/chat"
    assert calls[0][1]["messages"] == [{"role": "user", "content": "Only this prompt."}]
    assert calls[0][1]["options"] == {"temperature": 0}
    assert prompt_tokens == 2 and completion_tokens == 1


def test_direct_adapter_applies_configured_reply_limit(monkeypatch):
    calls = []

    def fake_post(url, payload, timeout):
        calls.append((url, payload, timeout))
        return {"message": {"content": "answer"}}

    monkeypatch.setattr(runner.ollamaapi, "post_json_direct", fake_post)
    entry = config.ModelEntry(name="local-test", tag="fixture", backend="local", max_tokens=49152)
    response, _, _, _ = runner._response(entry, "Only this prompt.", None)
    assert response == "answer"
    assert calls[0][1]["options"] == {"temperature": 0, "num_predict": 49152}


def test_direct_ollama_transport_ignores_configured_http_proxy(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"models": []}')

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"received": true}')

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setenv("no_proxy", "")
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/chat"
        assert runner.ollamaapi.post_json_direct(url, {"ping": True}, timeout=2) == {"received": True}
        assert runner.ollamaapi.fetch_json_direct(
            f"http://127.0.0.1:{server.server_port}/api/tags", timeout=2
        ) == {"models": []}
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()


def test_direct_pack_runs_write_distinct_pack_identity_rows(monkeypatch, tmp_path, capsys):
    """Also a fault here: a model named only in the person's settings file cannot run."""
    (tmp_path / "models.toml").write_text('["listed"]\ntag = "listed:latest"\nbackend = "local"\n')
    monkeypatch.setattr(settings, "DEFAULT_PATH", tmp_path / "settings.toml")
    monkeypatch.setattr(runner.ollamaapi, "fetch_json_direct", lambda *_args, **_kwargs: {
        "models": [{"name": "fixture", "digest": "build-sha"}]
    })
    monkeypatch.setattr(runner.ollamaapi, "post_json_direct", lambda *_args, **_kwargs: GLIMMER_SHOW)
    monkeypatch.setattr(runner, "_response", lambda _entry, _prompt, _think: ("stub", 0.1, 3, 2))
    monkeypatch.setattr(runner, "grade", lambda pack, *_: (
        {"strict_constraints": [False], "strict_prompt_pass": False,
         "loose_constraints": [True], "loose_prompt_pass": True}
        if pack == "ifbench" else True
    ))
    for pack, results_name in [
        ("ifbench", "ifbench"),
        ("natural-plan-calendar-scheduling", "natural-plan"),
    ]:
        monkeypatch.setattr(runner, "ROOT", tmp_path)
        monkeypatch.setattr(runner, "_jsonl", lambda path: (
            [{"id": "stub", "prompt": "stub"}] if path.name == "cases.jsonl"
            else [{"id": "stub", "instruction_id_list": ["fake"], "kwargs": [{}], "golden_plan": "Monday, 9:00 - 10:00"}]
        ))
        output = tmp_path / f"results-{results_name}.csv"
        for max_tokens in (None, 49152):
            settings.DEFAULT_PATH.write_text(
                '[models."local-test"]\ntag = "fixture"\nbackend = "local"\n'
                'context_length = 64000\nthinking = "low"\n'
                + (f"max_tokens = {max_tokens}\n" if max_tokens else "")
            )
            assert runner.run("local-test", pack) == 0
        with output.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        assert [row["task_pack"] for row in rows] == [pack, pack]
        assert [row["task_pack_version"] for row in rows] == [PACKS[pack][0]] * 2
        assert [row["model_digest"] for row in rows] == ["build-sha", "build-sha"]
        assert [row["context_length"] for row in rows] == ["", ""]
        assert [row["thinking"] for row in rows] == ["low", "low"]
        assert [json.loads(row["sampling_params"])["effective"] for row in rows] == [
            {"temperature": 0, "max_tokens": None, "thinking": "low"},
            {"temperature": 0, "max_tokens": 49152, "thinking": "low"},
        ]
        # Intent: every saved row holds the reply, for both packs.
        assert [json.loads(row["notes"])["response"] for row in rows] == ["stub", "stub"]
        if pack == "ifbench":
            assert json.loads(rows[0]["notes"])["loose_prompt_pass"] is True
        report_output = io.StringIO()
        assert report.run(path=output, out=report_output, fmt="json") == 0
        benches = json.loads(report_output.getvalue())["benches"]
        assert {bench["measurement"]["max_tokens"] for bench in benches} == {None, 49152}
    assert "fake strict 0/1 loose 1/1" in capsys.readouterr().out




def _run_answer_pack(monkeypatch, tmp_path, entry_thinking, *extra):
    """Run one stub case through the command line and return what Ollama was sent."""
    (tmp_path / "settings.toml").write_text(
        '[models."glimmer"]\ntag = "muse-glimmer-1.5:30b-nvfp4-64k"\nbackend = "local"\n'
        + (f'thinking = "{entry_thinking}"\n' if entry_thinking else "")
    )
    monkeypatch.setattr(settings, "DEFAULT_PATH", tmp_path / "settings.toml")
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    (tmp_path / "models.toml").write_text("")
    monkeypatch.setattr(runner, "_jsonl", lambda path: (
        [{"id": "stub", "prompt": "stub"}] if path.name == "cases.jsonl"
        else [{"id": "stub", "golden_plan": "Monday, 9:00 - 10:00"}]
    ))
    monkeypatch.setattr(runner.ollamaapi, "fetch_json_direct", lambda *_args, **_kwargs: {"models": []})
    chats = []

    def fake_post(url, payload, timeout):
        if url.endswith("/api/show"):
            return GLIMMER_SHOW
        chats.append(payload)
        return {"message": {"content": "Monday, 9:00 - 10:00"}}

    monkeypatch.setattr(runner.ollamaapi, "post_json_direct", fake_post)
    code = cli.main(["answer-pack", "--model", "glimmer",
                     "--pack", "natural-plan-calendar-scheduling", *extra])
    output = tmp_path / "results-natural-plan.csv"
    rows = list(csv.DictReader(output.open(newline="", encoding="utf-8"))) if output.exists() else []
    return code, chats, rows


@pytest.mark.parametrize("entry_thinking, extra, sent", [
    ("low", (), "low"),
    ("low", ("--thinking", "high"), "high"),
    (None, ("--thinking", "medium"), "medium"),
])
def test_answer_pack_job_sets_the_thinking_level(monkeypatch, tmp_path, entry_thinking, extra, sent):
    """Intent: each job can set the level, or the model runs at its own default (xhigh here)."""
    code, chats, rows = _run_answer_pack(monkeypatch, tmp_path, entry_thinking, *extra)
    assert code == 0
    assert [chat["think"] for chat in chats] == [sent]
    assert [row["thinking"] for row in rows] == [sent]
    assert json.loads(rows[0]["sampling_params"])["effective"]["thinking"] == sent


@pytest.mark.parametrize("level", ["off", ""])
def test_answer_pack_refuses_a_level_the_model_lacks_before_any_prompt(monkeypatch, tmp_path, capsys, level):
    """Intent: a job never records a thinking level that the model did not run at."""
    code, chats, rows = _run_answer_pack(monkeypatch, tmp_path, "low", "--thinking", level)
    assert (code, chats, rows) == (1, [], [])
    assert f"unsupported thinking setting {level!r}" in capsys.readouterr().err
