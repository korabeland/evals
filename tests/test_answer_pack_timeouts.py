import csv
import json
import socket
import sys
import types

import config
from answer_packs import runner


def test_ifbench_generation_timeout_is_failed_and_counts_in_prompt_denominator(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "_jsonl", lambda path: (
        [{"id": "stub", "prompt": "stub"}] if path.name == "cases.jsonl"
        else [{"id": "stub", "instruction_id_list": ["fake"], "kwargs": [{}]}]
    ))
    monkeypatch.setattr(runner.ollamaapi, "fetch_json_direct", lambda *_args, **_kwargs: {
        "models": [{"name": "fixture", "digest": "build-sha"}]
    })

    def timeout(_entry, _prompt):
        raise socket.timeout()

    monkeypatch.setattr(runner, "_response", timeout)
    entry = config.ModelEntry(name="local-test", tag="fixture", backend="local")
    monkeypatch.setattr(runner.config, "load_models", lambda _path: {"local-test": entry})
    monkeypatch.setitem(sys.modules, "nltk", types.SimpleNamespace(
        data=types.SimpleNamespace(find=lambda _resource: None)
    ))

    assert runner.run("local-test", "ifbench") == 0
    captured = capsys.readouterr()
    assert "strict prompt pass: 0/1" in captured.out
    assert "loose prompt pass: 0/1" in captured.out
    with (tmp_path / "results-ifbench.csv").open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["status"] == "fail"
    assert row["failure_reason"] == "timeout"


def test_pack_rows_only_record_effective_chat_settings(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "_jsonl", lambda path: (
        [{"id": "stub", "prompt": "stub"}] if path.name == "cases.jsonl"
        else [{"id": "stub", "golden_plan": "Monday, 9:00 - 10:00"}]
    ))
    monkeypatch.setattr(runner.ollamaapi, "fetch_json_direct", lambda *_args, **_kwargs: {
        "models": [{"name": "fixture", "digest": "build-sha"}]
    })
    monkeypatch.setattr(runner, "_response", lambda *_args: ("stub", 0.1, 3, 2))
    monkeypatch.setattr(runner, "grade", lambda *_args: True)
    entry = config.ModelEntry(
        name="local-test", tag="fixture", backend="local", max_tokens=49152,
        context_length=64000, thinking="low"
    )
    monkeypatch.setattr(runner.config, "load_models", lambda _path: {"local-test": entry})

    assert runner.run("local-test", "natural-plan-calendar-scheduling") == 0
    with (tmp_path / "results-natural-plan.csv").open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    assert row["context_length"] == ""
    assert row["thinking"] == ""
    assert json.loads(row["sampling_params"])["effective"] == {
        "temperature": 0,
        "max_tokens": 49152,
    }
