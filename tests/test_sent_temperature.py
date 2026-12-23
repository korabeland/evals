"""Results record the temperature harness requests actually carried.

Source: the stated goal "evals records the temperature actually sent on failed
requests and on cloud harness requests".
"""

import json

import pytest

import config
import resultslog
import runner
from test_proxy import free_port, stub_upstream
from test_runner import fake_adapter, make_pack, write_script

_LOCAL = 'backend="local"\n'
_CLOUD = 'backend="openrouter"\nfree_tier=true\napi_key_env="EVAL_TEST_KEY"\n'
_ABSENT = object()


@pytest.mark.parametrize(
    "route,registry,client,status,sent,column",
    [
        pytest.param(_LOCAL, 0.6, [1.3], 400, 0.6, None, id="local-rejected"),
        pytest.param(_CLOUD, 0.6, [1.3], 400, 0.6, None, id="cloud-rejected"),
        pytest.param(_CLOUD, None, [1.3], 200, 1.3, None, id="cloud-client-value"),
        pytest.param(_CLOUD, 0.6, [1.3], 200, 0.6, 0.6, id="cloud-override"),
        pytest.param(_LOCAL, None, [1.3], 200, None, None, id="local-omitted"),
        pytest.param(_CLOUD, None, [1.3, None], 200, [1.3, None], None, id="varied"),
        pytest.param(_LOCAL, 0.6, [], 200, _ABSENT, None, id="local-no-request"),
    ],
)
def test_row_and_sidecar_record_what_was_sent(
    tmp_path, monkeypatch, route, registry, client, status, sent, column
):
    def upstream(handler):
        if handler.path.endswith(("/chat/completions", "/api/chat")):
            code = status
            reply = (
                {"message": {"content": "ok"}, "done": True}
                if handler.path == "/api/chat"
                else {"choices": []}
            )
            reply.update(prompt_eval_count=1, eval_count=1)
        else:
            code, reply = 200, {"models": []}
        payload = json.dumps(reply).encode()
        handler.send_response(code)
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    script = write_script(
        tmp_path,
        "request.py",
        f"""
import json, os, urllib.error, urllib.request
for temperature in {client!r}:
    body = {{"model": "toy", "messages": [], "stream": False}}
    if temperature is not None:
        body["temperature"] = temperature
    request = urllib.request.Request(
        os.environ["EVAL_TEST_URL"] + "/v1/chat/completions",
        json.dumps(body).encode(),
        {{"Content-Type": "application/json"}},
    )
    try:
        urllib.request.urlopen(request, timeout=5).read()
    except urllib.error.HTTPError:
        pass
open("output.txt", "w").write("NOT READY")
""",
    )
    adapter = fake_adapter(script)
    command = adapter.command

    def proxied_command(prompt, entry, proxy_url):
        argv, env = command(prompt, entry, proxy_url)
        return argv, {**env, "EVAL_TEST_URL": proxy_url}

    adapter.command = proxied_command
    monkeypatch.setattr(config, "HARNESSES", {"fake": adapter})
    monkeypatch.setattr(runner, "get_adapter", lambda *_: adapter)
    monkeypatch.setattr(runner, "PROXY_PORT", free_port())
    monkeypatch.setenv("EVAL_TEST_KEY", "fake")
    results = tmp_path / "results.csv"

    with stub_upstream(upstream) as (port, _):
        models = tmp_path / "models.toml"
        models.write_text(
            f'[toy]\ntag="vendor/toy:free"\n{route}upstream="http://127.0.0.1:{port}"\n'
            + (f"temperature={registry}\n" if registry is not None else "")
        )
        assert (
            runner.run(
                ["toy"],
                ["fake"],
                "toy-pack",
                models_toml=models,
                tasks_dir=make_pack(tmp_path),
                results_path=results,
            )
            == 0
        )

    [row] = resultslog.read(results)
    metadata = json.loads(row["sampling_params"])
    # A failed cell keeps its workspace, which the row's notes name.
    workspace = row["notes"].split(";")[0]
    sidecar = json.loads((runner.Path(workspace) / "settings.json").read_text())
    assert metadata.get("sent_temperature", _ABSENT) == sent
    assert sidecar["sent"].get("temperature", _ABSENT) == sent
    assert "temperature" not in sidecar["sent"].get("sampling", {})
    assert row["temperature"] == column
