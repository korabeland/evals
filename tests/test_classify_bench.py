"""Classifier bench tests use fake Ollama responses and never invoke a model."""

import json
import pytest

from benches import classify_bench
import config
import resultslog
import cli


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
                return {"answers": {"label": {"choice": prediction, "confidence": 0.8}}}
            passed = ("FILE output.txt\nREADY\n" in payload["state"] and
                      "FILE output.txt\nready\n" not in payload["state"])
            return {"answers": {"label": {"noul": 0.9 if passed else 0.1}}}
        assert url.endswith("/api/chat")
        state = payload["messages"][0]["content"]
        if mode == "router":
            item = next((item for item in classify_bench._router_items()
                         if item["prompt"] in state), None)
            prediction = next(iter(item["passed"]), "35B") if item else "35B"
        else:
            passed = ("FILE output.txt\nREADY\n" in state and
                      "FILE output.txt\nready\n" not in state)
            prediction = "pass" if passed else "fail"
        content = json.dumps({"choice": prediction, "confidence": 0.8})
        return {"message": {"content": content}, "done_reason": "stop"}

    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", fake_post)
    assert classify_bench.run(entry, results_path, mode) == 0
    rows = resultslog.read(results_path)
    assert len(rows) == (40 if mode == "router" else 4)
    assert all(row["wall_time_s"] is not None for row in rows)
    assert any(row["status"] == "pass" for row in rows)
    assert any(row["status"] == "fail" for row in rows)
    assert any(url.endswith("/api/show") for url, _ in calls)
    if decision:
        assert any(url.endswith("/v1/systemone") for url, _ in calls)
        assert not any(url.endswith("/api/chat") for url, _ in calls)
    else:
        assert any(url.endswith("/api/chat") for url, _ in calls)
        assert not any(url.endswith("/v1/systemone") for url, _ in calls)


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
    assert row["status"] == "pass"
    output = capsys.readouterr().out
    assert "input-trimmed=1" in output
    assert "judge exclusions: runs=3; input-trimmed=1" in output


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
