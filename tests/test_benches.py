"""Tests for the direct-call benchmarks (unit U9) — no network.

The shared HTTP helpers (ollamaapi.post_json / ollamaapi.fetch_json) get
monkeypatched with fixed responses so rows are deterministic.
check_response fixtures pin the grading contract (fenced JSON accepted,
numeric 5 == 5.0, everything else rejected) independent of any HTTP call.
"""

import json

import pytest

import cli
import benches
import config
import ollamaapi
import resultslog
from benches import speed_bench, tool_bench

# ---------------------------------------------------------------------------
# check_response fixtures (plan-binding)
# ---------------------------------------------------------------------------

WEATHER_EXPECTED = {
    "name": "get_weather",
    "arguments": {"city": "Tokyo", "unit": "celsius"},
}


def test_check_response_bare_json_ok():
    text = json.dumps(WEATHER_EXPECTED)
    ok, reason = tool_bench.check_response(text, WEATHER_EXPECTED)
    assert ok, reason


def test_check_response_fenced_json_ok():
    # Pinned decision: a JSON tool call wrapped in ```json fences is ACCEPTED.
    text = "```json\n" + json.dumps(WEATHER_EXPECTED) + "\n```"
    ok, reason = tool_bench.check_response(text, WEATHER_EXPECTED)
    assert ok, reason


def test_check_response_bare_fence_without_json_language_tag_ok():
    text = "```\n" + json.dumps(WEATHER_EXPECTED) + "\n```"
    ok, reason = tool_bench.check_response(text, WEATHER_EXPECTED)
    assert ok, reason


def test_check_response_wrong_tool_name_not_ok():
    text = json.dumps({"name": "get_time", "arguments": WEATHER_EXPECTED["arguments"]})
    ok, reason = tool_bench.check_response(text, WEATHER_EXPECTED)
    assert not ok
    assert "get_time" in reason


def test_check_response_malformed_json_not_ok():
    text = '{"name": "get_weather", "arguments": {'
    ok, reason = tool_bench.check_response(text, WEATHER_EXPECTED)
    assert not ok


def test_check_response_prose_with_no_json_not_ok():
    text = "Sure, I would check the weather for Tokyo in Celsius for you."
    ok, reason = tool_bench.check_response(text, WEATHER_EXPECTED)
    assert not ok
    assert "no JSON" in reason


def test_check_response_missing_arg_not_ok():
    text = json.dumps({"name": "get_weather", "arguments": {"city": "Tokyo"}})
    ok, reason = tool_bench.check_response(text, WEATHER_EXPECTED)
    assert not ok
    assert "missing" in reason


def test_check_response_extra_arg_not_ok():
    text = json.dumps(
        {
            "name": "get_weather",
            "arguments": {"city": "Tokyo", "unit": "celsius", "days": 3},
        }
    )
    ok, reason = tool_bench.check_response(text, WEATHER_EXPECTED)
    assert not ok
    assert "extra" in reason


def test_check_response_numeric_int_vs_float_ok():
    expected = {
        "name": "convert_units",
        "arguments": {"value": 5, "from_unit": "miles", "to_unit": "kilometers"},
    }
    text = json.dumps(
        {
            "name": "convert_units",
            "arguments": {"value": 5.0, "from_unit": "miles", "to_unit": "kilometers"},
        }
    )
    ok, reason = tool_bench.check_response(text, expected)
    assert ok, reason


# ---------------------------------------------------------------------------
# Shared test helpers
# ---------------------------------------------------------------------------


def make_entry(**overrides):
    fields = dict(
        name="toy-model",
        tag="toy-model:latest",
        backend="local",
        context_length=8192,
        temperature=0.2,
        thinking=None,
    )
    fields.update(overrides)
    return config.ModelEntry(**fields)


# ---------------------------------------------------------------------------
# Speed bench
# ---------------------------------------------------------------------------


def test_speed_bench_rows_have_computed_rates_and_memory(tmp_path, monkeypatch):
    entry = make_entry()
    results_path = tmp_path / "results.csv"

    def fake_post(url, payload, timeout=None):
        assert url == benches.DEFAULT_UPSTREAM + "/api/generate"
        assert payload["model"] == "toy-model:latest"
        assert payload["stream"] is False
        assert payload["options"]["num_predict"] == speed_bench.NUM_PREDICT
        n = len(payload["prompt"].split())
        return {
            "prompt_eval_count": n,
            "eval_count": 128,
            # prompt_eval_duration = n ms -> prefill rate = n / (n * 1e-3) = 1000 tok/s
            "prompt_eval_duration": n * 1_000_000,
            # eval_duration = 256 ms -> decode rate = 128 / 0.256 = 500 tok/s
            "eval_duration": 128 * 2_000_000,
            "total_duration": n * 1_000_000 + 128 * 2_000_000 + 500_000,
        }

    def fake_fetch(url, timeout=None):
        assert url == benches.DEFAULT_UPSTREAM + "/api/ps"
        return {
            "models": [{"name": "toy-model:latest", "size_vram": 4 * 1024 * 1024 * 1024}]
        }

    monkeypatch.setattr(ollamaapi, "post_json", fake_post)
    monkeypatch.setattr(ollamaapi, "fetch_json", fake_fetch)

    assert speed_bench.run(entry, results_path, prompt_sizes=(128, 512)) == 0

    rows = resultslog.read(results_path)
    assert [r["condition"] for r in rows] == ["prompt_size=128", "prompt_size=512"]
    assert all(r["status"] == "pass" for r in rows)
    assert all(r["harness"] == "direct" for r in rows)
    assert all(r["harness_version"] is None for r in rows)
    assert all(r["task_pack"] == "benches" for r in rows)
    assert all(r["task_pack_version"] == "1" for r in rows)
    assert all(r["task"] == "speed" for r in rows)
    assert all(r["model_tag"] == "toy-model:latest" for r in rows)
    assert all(r["context_length"] == 8192 for r in rows)
    # The speed request sends no temperature, so the row must not claim the
    # registry value (0.2).
    assert all(r["temperature"] is None for r in rows)

    row128 = rows[0]
    assert row128["prompt_tokens"] == 128
    assert row128["completion_tokens"] == 128
    assert row128["prefill_tokens_per_sec"] == pytest.approx(1000.0)
    assert row128["decode_tokens_per_sec"] == pytest.approx(500.0)
    assert row128["ollama_tokens_per_sec"] == pytest.approx(500.0)
    assert row128["peak_memory_mb"] == 4096

    row512 = rows[1]
    assert row512["prompt_tokens"] == 512
    # decode length is uniform across sizes (num_predict fixed) -> same rate
    assert row512["decode_tokens_per_sec"] == pytest.approx(500.0)
    assert row512["ollama_tokens_per_sec"] == pytest.approx(500.0)
    assert row512["peak_memory_mb"] == 4096


def test_speed_bench_error_row_on_one_size_continues_to_next(tmp_path, monkeypatch):
    entry = make_entry()
    results_path = tmp_path / "results.csv"

    def fake_post(url, payload, timeout=None):
        n = len(payload["prompt"].split())
        if n == 512:
            raise ConnectionError("connection refused")
        return {
            "prompt_eval_count": n,
            "eval_count": 128,
            "prompt_eval_duration": n * 1_000_000,
            "eval_duration": 128 * 2_000_000,
            "total_duration": 999_000_000,
        }

    def fake_fetch(url, timeout=None):
        return {"models": [{"name": "toy-model:latest", "size_vram": 1024 * 1024}]}

    monkeypatch.setattr(ollamaapi, "post_json", fake_post)
    monkeypatch.setattr(ollamaapi, "fetch_json", fake_fetch)

    assert speed_bench.run(entry, results_path, prompt_sizes=(128, 512, 2048)) == 0

    rows = resultslog.read(results_path)
    assert [r["condition"] for r in rows] == [
        "prompt_size=128",
        "prompt_size=512",
        "prompt_size=2048",
    ]
    assert rows[0]["status"] == "pass"
    assert rows[1]["status"] == "error"
    assert "connection refused" in rows[1]["failure_reason"]
    assert rows[2]["status"] == "pass"


# ---------------------------------------------------------------------------
# Tool bench
# ---------------------------------------------------------------------------


def test_tool_bench_rows_pass_pass_fail(tmp_path, monkeypatch):
    entry = make_entry(temperature=0.6)
    results_path = tmp_path / "results.csv"
    items = tool_bench.TOOL_ITEMS
    ids = [item["id"] for item in items]

    responses = {}
    responses[ids[0]] = json.dumps(items[0]["expected"])  # bare, correct
    responses[ids[1]] = (
        "```json\n" + json.dumps(items[1]["expected"]) + "\n```"
    )  # fenced, correct
    wrong = {"name": "not-a-real-tool", "arguments": items[2]["expected"]["arguments"]}
    responses[ids[2]] = json.dumps(wrong)  # wrong tool name
    for item in items[3:]:
        responses[item["id"]] = json.dumps(item["expected"])  # keep the run clean

    def fake_post(url, payload, timeout=None):
        assert url == benches.DEFAULT_UPSTREAM + "/api/chat"
        assert payload["model"] == "toy-model:latest"
        assert payload["stream"] is False
        assert payload["options"]["temperature"] == 0
        content = payload["messages"][0]["content"]
        for item in items:
            if item["tool"]["name"] in content and item["user_request"] in content:
                return {
                    "message": {"role": "assistant", "content": responses[item["id"]]},
                    "prompt_eval_count": 50,
                    "eval_count": 20,
                    "eval_duration": 2_000_000_000,
                }
        raise AssertionError("prompt did not match any known tool item")

    monkeypatch.setattr(ollamaapi, "post_json", fake_post)

    assert tool_bench.run(entry, results_path) == 0

    rows = resultslog.read(results_path)
    assert [r["condition"] for r in rows] == [f"item={i}" for i in ids]
    # Requests carry temperature 0, so rows record 0, not the entry's 0.6.
    assert all(r["temperature"] == 0 for r in rows)
    assert rows[0]["status"] == "pass"
    assert rows[1]["status"] == "pass"
    assert rows[2]["status"] == "fail"
    assert rows[2]["failure_reason"] == "wrong_answer"
    assert "not-a-real-tool" in rows[2]["notes"]
    assert all(r["harness"] == "direct" for r in rows)
    assert all(r["task_pack"] == "benches" for r in rows)
    assert all(r["task"] == "tool" for r in rows)
    assert rows[0]["prompt_tokens"] == 50
    assert rows[0]["completion_tokens"] == 20
    assert all(r["ollama_tokens_per_sec"] == pytest.approx(10.0) for r in rows)


def test_tool_bench_error_row_on_transport_exception_continues(tmp_path, monkeypatch):
    entry = make_entry()
    results_path = tmp_path / "results.csv"
    items = tool_bench.TOOL_ITEMS
    first_id = items[0]["id"]

    def fake_post(url, payload, timeout=None):
        content = payload["messages"][0]["content"]
        if items[0]["tool"]["name"] in content:
            raise ConnectionError("connection refused")
        for item in items:
            if item["tool"]["name"] in content:
                return {
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(item["expected"]),
                    }
                }
        raise AssertionError("prompt did not match any known tool item")

    monkeypatch.setattr(ollamaapi, "post_json", fake_post)

    assert tool_bench.run(entry, results_path) == 0

    rows = resultslog.read(results_path)
    assert rows[0]["condition"] == f"item={first_id}"
    assert rows[0]["status"] == "error"
    assert "connection refused" in rows[0]["failure_reason"]
    assert all(r["status"] in ("pass", "error") for r in rows)
    assert len(rows) == len(items)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_bench_speed_unknown_model_names_valid_choices(tmp_path, monkeypatch, capsys):
    models_toml = tmp_path / "models.toml"
    models_toml.write_text(
        '["local-model"]\ntag = "m"\nbackend = "local"\n'
    )
    monkeypatch.setattr(cli, "DEFAULT_MODELS_TOML", models_toml)

    rc = cli.main(["bench", "speed", "--model", "bogus"])

    assert rc == 1
    err = capsys.readouterr().err
    assert "bogus" in err
    assert "local-model" in err


def test_bench_tool_unknown_model_names_valid_choices(tmp_path, monkeypatch, capsys):
    models_toml = tmp_path / "models.toml"
    models_toml.write_text(
        '["local-model"]\ntag = "m"\nbackend = "local"\n'
    )
    monkeypatch.setattr(cli, "DEFAULT_MODELS_TOML", models_toml)

    rc = cli.main(["bench", "tool", "--model", "bogus"])

    assert rc == 1
    err = capsys.readouterr().err
    assert "bogus" in err
    assert "local-model" in err


@pytest.mark.parametrize("bench_name", ["speed", "tool"])
@pytest.mark.parametrize("backend,tag,free_tier,reason", [
    ("ollama-cloud", "gpt-oss:120b-cloud", False, "free_tier=true"),
    ("metered", "paid-model", True, "paid metered routes are disabled"),
    ("openrouter", "vendor/paid", True, "must end in :free"),
    ("openrouter", "vendor/model:free", True, "require a native Ollama backend"),
])
@pytest.mark.parametrize("via_cli", [False, True])
def test_benches_reject_ineligible_cloud_before_execution(
    tmp_path, monkeypatch, capsys, bench_name, backend, tag, free_tier, reason, via_cli
):
    results_path = tmp_path / "results.csv"
    entry = make_entry(backend=backend, tag=tag, free_tier=free_tier)

    def unexpected(*args, **kwargs):
        raise AssertionError("ineligible model reached execution")

    monkeypatch.setattr(ollamaapi, "post_json", unexpected)
    monkeypatch.setattr(ollamaapi, "fetch_json", unexpected)
    monkeypatch.setattr(resultslog, "new_run_id", unexpected)
    monkeypatch.setattr(resultslog, "suite_commit", unexpected)
    monkeypatch.setattr(resultslog, "append", unexpected)
    if via_cli:
        models_toml = tmp_path / "models.toml"
        models_toml.write_text(
            f'["toy-model"]\ntag="{tag}"\nbackend="{backend}"\n'
            f'free_tier={str(free_tier).lower()}\n'
        )
        monkeypatch.setattr(cli, "DEFAULT_MODELS_TOML", models_toml)
        monkeypatch.setattr(resultslog, "DEFAULT_PATH", results_path)
        rc = cli.main(["bench", bench_name, "--model", "toy-model"])
    else:
        bench = speed_bench if bench_name == "speed" else tool_bench
        rc = bench.run(entry, results_path)

    assert rc == 1
    assert reason in capsys.readouterr().err
    assert not results_path.exists()


@pytest.mark.parametrize("bench_name", ["speed", "tool"])
@pytest.mark.parametrize("via_cli", [False, True])
@pytest.mark.parametrize("api_key_env", [None, "EVAL_BENCH_KEY"])
def test_benches_use_configured_native_route_and_credentials(
    tmp_path, monkeypatch, bench_name, via_cli, api_key_env
):
    from test_proxy import stub_upstream

    def remote_responder(handler):
        if bench_name == "tool":
            received_body = json.loads(remote_seen[-1]["body"])
            prompt = received_body["messages"][0]["content"]
            item = next(item for item in tool_bench.TOOL_ITEMS if item["user_request"] in prompt)
            response = {"message": {"content": json.dumps(item["expected"])},
                        "eval_count": 1, "eval_duration": 1000}
        else:
            response = {"eval_count": 1, "eval_duration": 1000}
        data = json.dumps(response).encode()
        handler.send_response(200)
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    def native_responder(handler):
        response = {"message": {"content": "{}"}, "eval_count": 1,
                    "eval_duration": 1000}
        data = json.dumps(response).encode()
        handler.send_response(200)
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    with stub_upstream(native_responder) as (local_port, local_seen), stub_upstream(remote_responder) as (remote_port, remote_seen):
        upstream = f"http://127.0.0.1:{remote_port}/native/"
        monkeypatch.setattr(benches, "DEFAULT_UPSTREAM", f"http://127.0.0.1:{local_port}")
        monkeypatch.setenv(api_key_env or "OLLAMA_API_KEY", "native-bench-token")
        monkeypatch.setattr(resultslog, "suite_commit", lambda: "test-commit")
        results_path = tmp_path / "results.csv"
        entry = make_entry(backend="ollama-cloud", free_tier=True, upstream=upstream, api_key_env=api_key_env)
        if via_cli:
            models_toml = tmp_path / "models.toml"
            text = f'["toy-model"]\ntag="{entry.tag}"\nbackend="ollama-cloud"\nfree_tier=true\nupstream="{upstream}"\n'
            if api_key_env:
                text += f'api_key_env="{api_key_env}"\n'
            models_toml.write_text(text)
            monkeypatch.setattr(cli, "DEFAULT_MODELS_TOML", models_toml)
            monkeypatch.setattr(resultslog, "DEFAULT_PATH", results_path)
            args = ["bench", bench_name, "--model", entry.name]
            if bench_name == "speed":
                args += ["--sizes", "128"]
            rc = cli.main(args)
        else:
            if bench_name == "speed":
                rc = speed_bench.run(entry, results_path, prompt_sizes=(128,))
            else:
                rc = tool_bench.run(entry, results_path)
        assert rc == 0
        assert not local_seen
        assert len(remote_seen) == (1 if bench_name == "speed" else len(tool_bench.TOOL_ITEMS))
        for request in remote_seen:
            assert request["method"] == "POST"
            assert request["path"] == "/native/api/" + ("generate" if bench_name == "speed" else "chat")
            assert request["headers"]["Authorization"] == "Bearer native-bench-token"
            assert json.loads(request["body"])["model"] == "toy-model:latest"
        rows = resultslog.read(results_path)
        assert len(rows) == len(remote_seen)
        assert all(row["status"] == "pass" for row in rows)
        assert all(json.loads(row["sampling_params"])["route"] == upstream.rstrip("/") for row in rows)
        assert all(row["peak_memory_mb"] is None for row in rows)
        assert all(row["ollama_tokens_per_sec"] is None for row in rows)
        assert "native-bench-token" not in results_path.read_text()


@pytest.mark.parametrize("bench_name", ["speed", "tool"])
@pytest.mark.parametrize("via_cli", [False, True])
@pytest.mark.parametrize("api_key_env", [None, "EVAL_BENCH_KEY"])
def test_benches_skip_remote_native_route_with_missing_key(
    tmp_path, monkeypatch, capsys, bench_name, via_cli, api_key_env
):
    key_env = api_key_env or "OLLAMA_API_KEY"
    monkeypatch.delenv(key_env, raising=False)
    entry = make_entry(backend="ollama-cloud", free_tier=True, upstream="https://example.invalid", api_key_env=api_key_env)
    results_path = tmp_path / "results.csv"

    def unexpected(*args, **kwargs):
        raise AssertionError("missing key reached execution")

    monkeypatch.setattr(ollamaapi, "post_json", unexpected)
    monkeypatch.setattr(ollamaapi, "fetch_json", unexpected)
    monkeypatch.setattr(resultslog, "new_run_id", unexpected)
    monkeypatch.setattr(resultslog, "suite_commit", unexpected)
    monkeypatch.setattr(resultslog, "append", unexpected)
    if via_cli:
        models_toml = tmp_path / "models.toml"
        text = f'["toy-model"]\ntag="{entry.tag}"\nbackend="ollama-cloud"\nfree_tier=true\nupstream="{entry.upstream}"\n'
        if api_key_env:
            text += f'api_key_env="{api_key_env}"\n'
        models_toml.write_text(text)
        monkeypatch.setattr(cli, "DEFAULT_MODELS_TOML", models_toml)
        monkeypatch.setattr(resultslog, "DEFAULT_PATH", results_path)
        rc = cli.main(["bench", bench_name, "--model", entry.name])
    else:
        bench = speed_bench if bench_name == "speed" else tool_bench
        rc = bench.run(entry, results_path)
    assert rc == 0
    assert f"skip toy-model: missing {key_env}" in capsys.readouterr().out
    assert not results_path.exists()
