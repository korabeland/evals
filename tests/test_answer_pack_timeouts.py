import csv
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

    def timeout(_entry, _prompt, _think):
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
