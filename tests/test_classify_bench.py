"""Classifier bench tests use fake Ollama responses and never invoke a model."""

import json
import io
import pytest
import urllib.error

from benches import classify_bench
import config
import resultslog
import cli
import report


def make_entry(name="toy-chat"):
    return config.ModelEntry(name=name, tag=f"{name}:latest", backend="local",
                             context_length=8192, temperature=0.2)


@pytest.mark.parametrize("mode", ["router", "judge"])
@pytest.mark.parametrize("decision", [False, True])
def test_classify_modes_and_model_kinds(tmp_path, monkeypatch, mode, decision):
    entry = make_entry("tev1-4b" if decision else "toy-chat")
    results_path = tmp_path / "results.csv"
    calls = []
    monkeypatch.setattr(classify_bench, "execution_route",
                        lambda _entry: ("http://ollama.test", {}))

    def fake_post(url, payload, timeout, headers=None):
        calls.append((url, payload))
        if url.endswith("/api/show"):
            return {"capabilities": ["decision"] if decision else ["completion"],
                    "model_info": {"llama.context_length": 4096}}
        if url.endswith("/v1/systemone"):
            question = payload["questions"]["label"]
            if question["type"] == "choice":
                item = next((item for item in classify_bench._router_items()
                             if item["prompt"] in payload["state"]), None)
                prediction = next(iter(item["passed"]), "35B") if item else "35B"
                probabilities = {choice: (0.7 if choice == prediction else 0.1)
                                 for choice in classify_bench.CHOICES}
                return {"answers": {"label": {
                    "choice": prediction, "probabilities": probabilities, "confidence": 0.322,
                }}}
            output_files = payload["state"].split("\n\nOUTPUT FILES:\n", 1)[-1]
            passed = ("FILE output.txt\nREADY\n" in output_files and
                      "FILE output.txt\nready\n" not in output_files)
            return {"answers": {"label": {"noul": 0.9 if passed else 0.1}}}
        assert url.endswith("/api/chat")
        state = payload["messages"][0]["content"]
        if mode == "router":
            item = next((item for item in classify_bench._router_items()
                         if item["prompt"] in state), None)
            prediction = next(iter(item["passed"]), "35B") if item else "35B"
        else:
            output_files = state.split("\n\nOUTPUT FILES:\n", 1)[-1]
            passed = ("FILE output.txt\nREADY\n" in output_files and
                      "FILE output.txt\nready\n" not in output_files)
            prediction = "pass" if passed else "fail"
        content = json.dumps({"choice": prediction, "confidence": 0.8})
        return {"message": {"content": content}, "done_reason": "stop",
                "eval_count": 42, "eval_duration": 2_000_000_000}

    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", fake_post)
    assert classify_bench.run(entry, results_path, mode) == 0
    rows = resultslog.read(results_path)
    assert len(rows) == (40 if mode == "router" else 4)
    assert all(row["wall_time_s"] is not None for row in rows)
    if not decision:
        assert all(row["ollama_tokens_per_sec"] == pytest.approx(21.0) for row in rows)
    assert any(row["status"] == "pass" for row in rows)
    if mode == "router":
        assert any(row["status"] == "fail" for row in rows)
    else:
        assert all(row["status"] == "pass" for row in rows)
    assert any(url.endswith("/api/show") for url, _ in calls)
    if decision:
        assert any(url.endswith("/v1/systemone") for url, _ in calls)
        assert not any(url.endswith("/api/chat") for url, _ in calls)
    else:
        assert any(url.endswith("/api/chat") for url, _ in calls)
        assert not any(url.endswith("/v1/systemone") for url, _ in calls)


def test_router_brier_uses_selected_choice_probability(tmp_path, monkeypatch, capsys):
    entry = make_entry("tev1-4b")
    monkeypatch.setattr(classify_bench, "execution_route",
                        lambda _entry: ("http://ollama.test", {}))
    monkeypatch.setattr(classify_bench, "_router_items", lambda: [{
        "id": "probability", "prompt": "choose a destination", "passed": ["9B-MTP"],
        "reference_seconds": {},
    }])

    def choice_response(url, payload, timeout, headers=None):
        if url.endswith("/api/show"):
            return {"capabilities": ["decision"]}
        return {"answers": {"label": {
            "choice": "9B-MTP",
            "probabilities": {"35B": 0.1, "9B": 0.1, "9B-MTP": 0.7, "cloud": 0.1},
            "confidence": 0.322,
        }}}

    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", choice_response)
    results_path = tmp_path / "router-calibration.csv"
    assert classify_bench.run(entry, results_path, "router") == 0
    row = resultslog.read(results_path)[0]
    assert "confidence=0.7" in row["notes"]
    assert "confidence Brier=0.090 (1 items)" in capsys.readouterr().out


def test_router_dataset_has_variants_and_inherited_labels():
    items = classify_bench._router_items()
    assert len(items) == 40
    original = {item["id"]: item for item in items if not item["variant"]}
    variants = [item for item in items if item["variant"]]
    assert len(original) == 11
    assert len(variants) == 29
    assert len({item["prompt"] for item in items}) == 40
    assert all(item["source_task"] in original for item in variants)
    assert all(item["passed"] == original[item["source_task"]]["passed"]
               for item in variants)
    assert all(set(item["reference_seconds"]) <= {"35B", "9B", "9B-MTP"}
               for item in items)
    assert any("9B-MTP" in item["passed"] for item in items)
    config_parser = next(item for item in items
                         if item["id"] == "coding_python_ladder/t1_config_parser")
    assert "9B" not in config_parser["passed"]
    assert "9B-MTP" in config_parser["passed"]
    assert "9B" in config_parser["reference_seconds"]
    assert "9B-MTP" in config_parser["reference_seconds"]


def test_chat_parser_rejects_unknown_and_reads_confidence():
    assert classify_bench._parse_chat('{"choice":"9B","confidence":0.75}', "router") == (
        "9B", 0.75
    )
    assert classify_bench._parse_chat('{"choice":"unknown"}', "router") == (None, None)
    assert classify_bench._parse_chat('{"choice":["35B","9B"]}', "router") == (None, None)
    assert classify_bench._parse_chat('["35B"]', "router") == (None, None)


def test_trimming_marks_long_inputs():
    kept, was_trimmed = classify_bench._trim_state("x" * 10000, 1000)
    assert was_trimmed
    assert "[Input truncated" in kept
    assert len(kept.encode("utf-8")) <= 3000


def test_judge_cases_fall_back_to_fixtures(tmp_path):
    cases, excluded = classify_bench._judge_cases(tmp_path / "no-results.csv")
    assert len(cases) == 4
    assert {case["passed"] for case in cases} == {True, False}
    assert all(case["id"].startswith("fixture/") for case in cases)
    assert excluded == 0
    assert next(c for c in cases if c["id"].endswith("extra-artifact"))["passed"]


def test_judge_uses_saved_verdict_and_filters_diagnostics(tmp_path):
    results_path = tmp_path / "results.csv"
    workspace = tmp_path / "evalrun-kept"
    workspace.mkdir()
    (workspace / "output.txt").write_text("READY\n")
    (workspace / "grader_stdout.txt").write_text('{"status":"pass"}\n')
    (workspace / "grader_stderr.txt").write_text("grader secret\n")
    (workspace / "hidden_tests.log").write_text("hidden expected value\n")
    (workspace / "harness_stdout.txt").write_text("agent transcript\n")
    (workspace / "harness_stdout_tail.txt").write_text("agent tail\n")
    (workspace / "harness_stderr.txt").write_text("agent error\n")
    (workspace / "irrelevant.pyc").write_bytes(b"bytecode")
    (workspace / "full-artifact.txt").write_text("x" * 13000)
    for index in range(9):
        (workspace / f"artifact-{index}.txt").write_text(f"artifact {index}")
    resultslog.append(results_path, {
        "run_id": "saved-verdict", "task_pack": "coding-python", "task": "create_file",
        "status": "fail", "failure_reason": "", "notes": str(workspace),
    })
    overridden = tmp_path / "evalrun-overridden"
    overridden.mkdir()
    (overridden / "grader_stdout.txt").write_text('{"status":"pass"}\n')
    resultslog.append(results_path, {
        "run_id": "override", "task_pack": "coding-python", "task": "create_file",
        "status": "fail", "failure_reason": "no_tool_calls", "notes": str(overridden),
    })
    resultslog.append(results_path, {
        "run_id": "timeout", "task_pack": "coding-python", "task": "create_file",
        "status": "fail", "failure_reason": "timeout", "notes": "",
    })
    resultslog.append(results_path, {
        "run_id": "not-workspace", "task_pack": "coding-python", "task": "create_file",
        "status": "pass", "failure_reason": "", "notes": str(tmp_path),
    })

    cases, excluded = classify_bench._judge_cases(results_path)
    assert len(cases) == 1 and cases[0]["passed"]
    assert excluded == 3
    rendered = cases[0]["files"]
    assert "FILE output.txt\nREADY" in rendered
    assert "x" * 13000 in rendered
    assert all(f"artifact {index}" in rendered for index in range(9))
    assert all(value not in rendered for value in
               ("grader secret", "hidden expected value", "agent transcript", "agent tail", "agent error"))
    assert "irrelevant.pyc" not in rendered


def test_trimmed_judge_input_is_counted_and_omitted_from_accuracy(tmp_path, monkeypatch, capsys):
    entry = make_entry("tev1-4b")
    results_path = tmp_path / "results.csv"
    monkeypatch.setattr(classify_bench, "execution_route",
                        lambda _entry: ("http://ollama.test", {}))
    monkeypatch.setattr(classify_bench, "_judge_cases", lambda _path: ([{
        "id": "long", "task": "task", "files": "x" * 10000, "passed": True,
    }], 3))
    sent = []

    def fake_post(url, payload, timeout, headers=None):
        if url.endswith("/api/show"):
            return {"capabilities": ["decision"], "model_info": {}}
        sent.append(payload["state"])
        return {"answers": {"label": {"noul": 0.9}}}

    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", fake_post)
    assert classify_bench.run(entry, results_path, "judge") == 0
    row = resultslog.read(results_path)[0]
    assert "[Input truncated" in sent[0]
    assert row["failure_reason"] == "input_trimmed"
    assert row["status"] == "error"
    output = capsys.readouterr().out
    assert "input-trimmed=1" in output
    assert "judge exclusions: runs=3; input-trimmed=1; refusals=0; input-limit-rejections=0" in output
    report_output = io.StringIO()
    assert report.run(path=results_path, out=report_output, fmt="json") == 0
    cell = json.loads(report_output.getvalue())["benches"][0]
    assert cell["valid_runs"] == 0 and cell["errors"] == 1


def test_empty_submission_with_grader_verdict_is_kept(tmp_path):
    results_path = tmp_path / "results.csv"
    workspace = tmp_path / "evalrun-empty"
    workspace.mkdir()
    (workspace / "grader_stdout.txt").write_text(
        '{"status":"fail","failure_reason":"no_artifact"}\n'
    )
    (workspace / "settings.json").write_text('{"requested":{}}')
    resultslog.append(results_path, {
        "run_id": "empty", "task_pack": "coding-python", "task": "create_file",
        "status": "fail", "failure_reason": "no_artifact", "notes": str(workspace),
    })
    cases, excluded = classify_bench._judge_cases(results_path)
    assert excluded == 0
    assert len(cases) == 1 and cases[0]["passed"] is False
    assert cases[0]["files"] == "No output files were created."


def test_systemone_size_rejection_is_refusal_not_outage(tmp_path, monkeypatch, capsys):
    entry = config.ModelEntry(name="toy-decision", tag="toy:decision", backend="local",
                              context_length=64000, temperature=0)
    monkeypatch.setattr(classify_bench, "execution_route",
                        lambda _entry: ("http://ollama.test", {}))
    monkeypatch.setattr(classify_bench, "_judge_cases", lambda _path: ([{
        "id": "oversized", "task": "task", "files": "x" * 70000, "passed": True,
    }], 0))
    calls = 0

    def size_rejection(url, payload, timeout, headers=None):
        nonlocal calls
        if url.endswith("/api/show"):
            return {"capabilities": ["decision"], "model_info": {}}
        calls += 1
        raise urllib.error.HTTPError(url, 413, "Too Large", {},
                                     io.BytesIO(b'{"error":"request body must not exceed 64 KiB"}'))

    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", size_rejection)
    results_path = tmp_path / "rejected.csv"
    assert classify_bench.run(entry, results_path, "judge") == 0
    row = resultslog.read(results_path)[0]
    assert calls == 1
    assert row["status"] == "fail"
    assert row["failure_reason"] == "input_limit_rejection"
    assert "input_trimmed=False" in row["notes"]
    assert "refusals=1; input-limit-rejections=1" in capsys.readouterr().out

    trimmed_entry = config.ModelEntry(name="laya-421m", tag="laya:decision", backend="local",
                                      context_length=1024, temperature=0)

    def token_limit_rejection(url, payload, timeout, headers=None):
        if url.endswith("/api/show"):
            return {"capabilities": ["decision"], "model_info": {}}
        raise urllib.error.HTTPError(
            url, 400, "Bad Request", {},
            io.BytesIO(b'{"error":"state has 1180 tokens; limit is 1024"}'),
        )

    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", token_limit_rejection)
    token_limit_path = tmp_path / "token-limit.csv"
    assert classify_bench.run(trimmed_entry, token_limit_path, "judge") == 0
    token_limit_row = resultslog.read(token_limit_path)[0]
    assert token_limit_row["status"] == "error"
    assert token_limit_row["failure_reason"] == "input_limit_rejection"
    assert "input_trimmed=True" in token_limit_row["notes"]
    assert "refusals=1; input-limit-rejections=1" in capsys.readouterr().out

    tev1_entry = config.ModelEntry(name="tev1-4b", tag="tev1:decision", backend="local",
                                   context_length=64000, temperature=0)

    def decoder_limit_rejection(url, payload, timeout, headers=None):
        if url.endswith("/api/show"):
            return {"capabilities": ["decision"], "model_info": {}}
        raise urllib.error.HTTPError(
            url, 400, "Bad Request", {},
            io.BytesIO("prompt 0 has 2180 tokens; expected 1–2050".encode()),
        )

    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", decoder_limit_rejection)
    decoder_path = tmp_path / "decoder-limit.csv"
    assert classify_bench.run(tev1_entry, decoder_path, "judge") == 0
    decoder_row = resultslog.read(decoder_path)[0]
    assert decoder_row["failure_reason"] == "input_limit_rejection"
    assert decoder_row["status"] == "error"
    assert "input_trimmed=True" in decoder_row["notes"]
    assert "refusals=1; input-limit-rejections=1" in capsys.readouterr().out

    def decoder_context_rejection(url, payload, timeout, headers=None):
        if url.endswith("/api/show"):
            return {"capabilities": ["decision"], "model_info": {}}
        raise urllib.error.HTTPError(
            url, 400, "Bad Request", {},
            io.BytesIO(b"prompt 0 requires 2052 context tokens for scoring; model has 2050"),
        )

    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", decoder_context_rejection)
    context_path = tmp_path / "decoder-context-limit.csv"
    assert classify_bench.run(tev1_entry, context_path, "judge") == 0
    context_row = resultslog.read(context_path)[0]
    assert context_row["failure_reason"] == "input_limit_rejection"
    assert context_row["status"] == "error"
    assert "input_trimmed=True" in context_row["notes"]
    assert "refusals=1; input-limit-rejections=1" in capsys.readouterr().out

    def server_error(url, payload, timeout, headers=None):
        if url.endswith("/api/show"):
            return {"capabilities": ["decision"], "model_info": {}}
        raise urllib.error.HTTPError(url, 500, "Server Error", {}, io.BytesIO(b'{"error":"offline"}'))

    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", server_error)
    outage_path = tmp_path / "outage.csv"
    assert classify_bench.run(entry, outage_path, "judge") == 0
    outage = resultslog.read(outage_path)[0]
    assert outage["status"] == "error"
    assert "HTTP Error 500" in outage["failure_reason"]
    assert "refusals=0; input-limit-rejections=0" in capsys.readouterr().out

    def unrelated_bad_request(url, payload, timeout, headers=None):
        if url.endswith("/api/show"):
            return {"capabilities": ["decision"], "model_info": {}}
        raise urllib.error.HTTPError(url, 400, "Bad Request", {},
                                     io.BytesIO(b'{"error":"invalid question schema"}'))

    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", unrelated_bad_request)
    bad_request_path = tmp_path / "bad-request.csv"
    assert classify_bench.run(entry, bad_request_path, "judge") == 0
    bad_request = resultslog.read(bad_request_path)[0]
    assert bad_request["status"] == "error"
    assert "HTTP Error 400" in bad_request["failure_reason"]
    assert "refusals=0; input-limit-rejections=0" in capsys.readouterr().out

    chat_entry = make_entry()

    def chat_token_limit(url, payload, timeout, headers=None):
        if url.endswith("/api/show"):
            return {"capabilities": ["completion"]}
        raise urllib.error.HTTPError(
            url, 400, "Bad Request", {},
            io.BytesIO(b'{"error":"prompt has 9000 tokens, exceeding context limit 8192"}'),
        )

    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", chat_token_limit)
    chat_path = tmp_path / "chat-token-limit.csv"
    assert classify_bench.run(chat_entry, chat_path, "judge") == 0
    chat_row = resultslog.read(chat_path)[0]
    assert chat_row["failure_reason"] == "input_limit_rejection"
    assert chat_row["status"] == "error"
    assert "input_trimmed=True" in chat_row["notes"]
    assert "refusals=1; input-limit-rejections=1" in capsys.readouterr().out


def test_unhashable_chat_choice_is_invalid_response(tmp_path, monkeypatch):
    entry = make_entry()
    monkeypatch.setattr(classify_bench, "execution_route",
                        lambda _entry: ("http://ollama.test", {}))
    monkeypatch.setattr(classify_bench, "_router_items", lambda: [{
        "id": "one", "prompt": "task", "passed": ["35B"], "reference_seconds": {},
    }])

    def malformed_choice(url, payload, timeout, headers=None):
        if url.endswith("/api/show"):
            return {"capabilities": ["completion"]}
        return {"message": {"content": '{"choice":["35B","9B"]}'}, "done_reason": "stop"}

    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", malformed_choice)
    results_path = tmp_path / "malformed.csv"
    assert classify_bench.run(entry, results_path, "router") == 0
    row = resultslog.read(results_path)[0]
    assert row["status"] == "fail" and row["failure_reason"] == "invalid_response"


def test_blank_and_non_workspace_notes_use_fixtures(tmp_path):
    results_path = tmp_path / "results.csv"
    resultslog.append(results_path, {
        "run_id": "blank", "task_pack": "coding-python", "task": "create_file",
        "status": "pass", "notes": "",
    })
    resultslog.append(results_path, {
        "run_id": "repository", "task_pack": "coding-python", "task": "create_file",
        "status": "pass", "notes": str(tmp_path),
    })
    cases, excluded = classify_bench._judge_cases(results_path)
    assert all(case["id"].startswith("fixture/") for case in cases)
    assert excluded == 2


def test_cli_accepts_classify_mode():
    args = cli.build_parser().parse_args(
        ["bench", "classify", "--model", "toy-chat", "--mode", "router"]
    )
    assert args.bench_kind == "classify"
    assert args.mode == "router"


def _thinking_model_post(url, payload, timeout, headers=None):
    """Fake a thinking model: with thinking on, 128 tokens are spent before any answer."""
    if url.endswith("/api/show"):
        return {"capabilities": ["completion"], "model_info": {"llama.context_length": 4096}}
    assert url.endswith("/api/chat")
    if payload.get("think") is False:
        return {"message": {"content": '{"choice":"35B","confidence":0.9}'}, "done_reason": "stop"}
    return {"message": {"content": "", "thinking": "hmm " * 100}, "done_reason": "length"}


def test_chat_models_are_asked_not_to_think(tmp_path, monkeypatch):
    entry = make_entry("toy-chat")
    results_path = tmp_path / "results.csv"
    monkeypatch.setattr(classify_bench, "execution_route", lambda _entry: ("http://ollama.test", {}))
    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", _thinking_model_post)
    assert classify_bench.run(entry, results_path, "router") == 0
    rows = resultslog.read(results_path)
    assert not any(row["failure_reason"] == "truncated" for row in rows)
    assert any(row["status"] == "pass" for row in rows)
    assert all(row["thinking"] == "off" for row in rows)


def test_real_truncation_still_recorded(tmp_path, monkeypatch):
    entry = make_entry("toy-chat")
    results_path = tmp_path / "results.csv"
    monkeypatch.setattr(classify_bench, "execution_route", lambda _entry: ("http://ollama.test", {}))

    def post(url, payload, timeout, headers=None):
        if url.endswith("/api/show"):
            return {"capabilities": ["completion"], "model_info": {"llama.context_length": 4096}}
        return {"message": {"content": '{"choice": "35B", "conf'}, "done_reason": "length"}

    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", post)
    assert classify_bench.run(entry, results_path, "router") == 0
    assert all(row["failure_reason"] == "truncated" for row in resultslog.read(results_path))
