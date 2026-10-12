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
            passed = "FILE output.txt\nREADY\n" in payload["state"] and "README.md" not in payload["state"]
            return {"answers": {"label": {"noul": 0.9 if passed else 0.1}}}
        assert url.endswith("/api/chat")
        state = payload["messages"][0]["content"]
        if mode == "router":
            item = next((item for item in classify_bench._router_items()
                         if item["prompt"] in state), None)
            prediction = next(iter(item["passed"]), "35B") if item else "35B"
        else:
            passed = "FILE output.txt\nREADY\n" in state and "README.md" not in state
            prediction = "pass" if passed else "fail"
        content = json.dumps({"choice": prediction, "confidence": 0.8})
        return {"message": {"content": content}, "done_reason": "stop"}

    monkeypatch.setattr(classify_bench.ollamaapi, "post_json", fake_post)
    assert classify_bench.run(entry, results_path, mode) == 0
    rows = resultslog.read(results_path)
    assert len(rows) == (44 if mode == "router" else 4)
    assert all(row["wall_time_s"] is not None for row in rows)
    assert any(row["status"] == "pass" for row in rows)
    assert any(row["status"] == "fail" for row in rows) if mode == "router" else all(
        row["status"] == "pass" for row in rows
    )
    assert any(url.endswith("/api/show") for url, _ in calls)
    if decision:
        assert any(url.endswith("/v1/systemone") for url, _ in calls)
        assert not any(url.endswith("/api/chat") for url, _ in calls)
    else:
        assert any(url.endswith("/api/chat") for url, _ in calls)
        assert not any(url.endswith("/v1/systemone") for url, _ in calls)


def test_router_dataset_has_variants_and_inherited_labels():
    items = classify_bench._router_items()
    assert len(items) >= 40
    original = {item["id"]: item for item in items if not item["variant"]}
    variants = [item for item in items if item["variant"]]
    assert len(original) == 11
    assert len(variants) == 33
    assert all(item["passed"] == original[item["source_task"]]["passed"]
               for item in variants)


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
    cases = classify_bench._judge_cases(tmp_path / "no-results.csv")
    assert len(cases) == 4
    assert {case["passed"] for case in cases} == {True, False}
    assert all(case["id"].startswith("fixture/") for case in cases)


def test_cli_accepts_classify_mode():
    args = cli.build_parser().parse_args(
        ["bench", "classify", "--model", "toy-chat", "--mode", "router"]
    )
    assert args.bench_kind == "classify"
    assert args.mode == "router"
