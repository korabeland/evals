import sys

import pytest

import resultslog
from scripts import smoke_screen


TASKS = ["create_file", "implement_function", "edit_code", "write_tests", "multi_step"]


@pytest.mark.parametrize("args", [[], ["--harness", "opencode", "--reps", "3"]])
@pytest.mark.parametrize("failed_task", [None, *TASKS])
def test_smoke_screen_runs_and_checks_complete_t0(tmp_path, monkeypatch, args, failed_task):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["smoke_screen.py", *args])
    monkeypatch.setattr(smoke_screen.ollamaapi, "fetch_json", lambda *args: {
        "models": [{"name": "qwen3.6-35b-a3b:latest"}]
    })
    expected_harnesses = ["opencode"] if args else ["pi", "opencode", "mini-swe-agent"]
    expected_reps = 3 if args else 1
    result_path = tmp_path / "artifacts" / "smoke-results.csv"
    resultslog.append(result_path, {"status": "error", "task": "historical"})

    def run(models, harnesses, pack, **kwargs):
        assert models == ["qwen3.6-35b-a3b"]
        assert harnesses == expected_harnesses
        assert pack == "coding-python"
        assert kwargs["task"] is None
        assert kwargs["reps"] == expected_reps
        assert kwargs["agent_cap_s"] == 90
        for harness in harnesses:
            for rep in range(kwargs["reps"]):
                for task in TASKS:
                    resultslog.append(kwargs["results_path"], {
                        "harness": harness, "repetition_index": rep, "task": task,
                        "status": "fail" if task == failed_task else "pass",
                    })
        return 0

    monkeypatch.setattr(smoke_screen.runner, "run", run)
    assert smoke_screen.main() == int(failed_task is not None)
    assert len(resultslog.read(result_path)) == 1 + len(expected_harnesses) * expected_reps * 5


def test_smoke_screen_rejects_incomplete_new_results(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["smoke_screen.py", "--harness", "pi"])
    monkeypatch.setattr(smoke_screen.ollamaapi, "fetch_json", lambda *args: {
        "models": [{"name": "qwen3.6-35b-a3b:latest"}]
    })
    path = tmp_path / "artifacts" / "smoke-results.csv"
    for task in TASKS:
        resultslog.append(path, {"task": task, "status": "pass"})

    def run(*args, **kwargs):
        resultslog.append(kwargs["results_path"], {"task": "create_file", "status": "pass"})
        return 0

    monkeypatch.setattr(smoke_screen.runner, "run", run)
    assert smoke_screen.main() == 1


@pytest.mark.parametrize('reps', ['0', '-1'])
def test_smoke_screen_rejects_noop_repetitions(monkeypatch, reps):
    monkeypatch.setattr(sys, 'argv', ['smoke_screen.py', '--reps', reps])
    def unexpected(*args):
        raise AssertionError('network request before argument validation')
    monkeypatch.setattr(smoke_screen.ollamaapi, 'fetch_json', unexpected)
    with pytest.raises(SystemExit) as failure:
        smoke_screen.main()
    assert failure.value.code == 2
