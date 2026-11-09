"""Cloud routes are explicit and free-only; credentials come from the environment."""
import pytest
import runner
from test_runner import make_pack


@pytest.mark.parametrize('pack,harness', [
    ('coding-python', 'pi'),
    ('coding-python', 'mini-swe-agent'),
    ('coding-python', 'opencode'),
    ('coding-python-ladder', 'pi'),
    ('coding-python-ladder', 'opencode'),
])
def test_minimax_registry_accepts_benchmark_matrix(tmp_path, monkeypatch, pack, harness):
    """Exercise shipped config and adapter generation, without running a model."""
    import json
    import config
    import socket
    from harnesses import get_adapter, opencode, pi
    from test_runner import StubProxy

    def unexpected(*args, **kwargs):
        raise AssertionError('attempted model metadata request')

    monkeypatch.setattr(socket, 'create_connection', unexpected)
    monkeypatch.setattr(runner, 'LoggingProxy', StubProxy)
    monkeypatch.setattr(pi, 'MODELS_JSON', tmp_path / 'pi' / 'models.json')
    monkeypatch.setattr(opencode, 'RUNTIME', tmp_path / 'opencode')

    name = 'minimax-m3.1-flash-cloud'
    entry = config.load_models(runner.MODELS_TOML)[name]
    config.validate_execution(entry)
    assert entry.tag == 'minimax-m3.1-flash:cloud'
    assert entry.backend == 'ollama-cloud'
    settings, defaults, notes = runner._runtime_settings(entry, 'http://unused')
    assert settings == {'context_length': None, 'temperature': None, 'thinking': None}
    assert defaults == {} and notes == []

    adapter = get_adapter(harness)
    url = 'http://127.0.0.1:18435'
    if harness == 'pi':
        adapter.prepare(entry, url)
        provider = json.loads(pi.MODELS_JSON.read_text())['providers']['eval-proxy']
        assert provider['baseUrl'] == url + '/v1'
        assert {'id': entry.tag} in provider['models']
    argv, env = adapter.command('PROMPT', entry, url)
    if harness == 'opencode':
        provider = json.loads(env['OPENCODE_CONFIG_CONTENT'])['provider']['eval-proxy']
        assert entry.tag in provider['models']
        assert provider['options']['baseURL'] == url + '/v1'
        assert 'eval-proxy/' + entry.tag in argv
    else:
        assert entry.tag in argv
    if harness == 'mini-swe-agent':
        assert url in argv

    # Zero repetitions exercises real pack/harness preflight, with no cells launched.
    result = tmp_path / 'rows.csv'
    assert runner.run([name], [harness], pack, reps=0, results_path=result) == 0
    assert not result.exists()


def test_missing_key_skips_without_proxy(tmp_path, monkeypatch, capsys):
    models = tmp_path / 'models.toml'
    models.write_text('[free]\ntag="vendor/m:free"\nbackend="openrouter"\nfree_tier=true\n')
    monkeypatch.delenv('OPENROUTER_API_KEY', raising=False)
    def unexpected(*args, **kwargs):
        raise AssertionError('started network activity')
    monkeypatch.setattr(runner, 'LoggingProxy', unexpected)
    result = tmp_path / 'rows.csv'
    assert runner.run(['free'], ['pi'], 'toy-pack', models_toml=models,
                      tasks_dir=make_pack(tmp_path), results_path=result) == 0
    assert not result.exists()
    assert 'skip free: missing OPENROUTER_API_KEY' in capsys.readouterr().out


def test_nvidia_defaults_and_free_tier_requirement(tmp_path, monkeypatch, capsys):
    import json
    import config
    from config import load_models
    from harnesses import pi

    models = tmp_path / 'models.toml'
    models.write_text('[nvidia]\ntag="openai/gpt-oss-120b"\nbackend="nvidia"\nfree_tier=true\n')
    entry = load_models(models)['nvidia']
    assert runner._upstream_for(entry) == 'https://integrate.api.nvidia.com'
    assert runner._credential_env(entry) == 'NVIDIA_API_KEY'
    config.validate_execution(entry)
    monkeypatch.setattr(pi, 'MODELS_JSON', tmp_path / 'pi' / 'models.json')
    pi.prepare(entry, 'http://127.0.0.1:18435')
    provider = json.loads(pi.MODELS_JSON.read_text())['providers']['eval-proxy']
    assert provider['baseUrl'] == 'http://127.0.0.1:18435/v1'
    assert {'id': 'openai/gpt-oss-120b'} in provider['models']

    models.write_text('[nvidia]\ntag="openai/gpt-oss-120b"\nbackend="nvidia"\n')
    assert runner.run(['nvidia'], ['pi'], 'toy-pack', models_toml=models,
                      tasks_dir=make_pack(tmp_path), results_path=tmp_path / 'rows.csv') == 1
    assert 'free_tier=true' in capsys.readouterr().err


def test_nvidia_fake_upstream_auth_digest_and_result_row(tmp_path, monkeypatch):
    import json
    import config
    import resultslog
    from test_runner import fake_adapter, write_script
    from test_proxy import stub_upstream, free_port

    def responder(handler):
        if handler.command == 'GET' and handler.path == '/v1/models':
            payload = json.dumps({
                'data': [{'id': 'openai/gpt-oss-120b', 'digest': 'fake-model-digest'}]
            }).encode()
        else:
            payload = json.dumps({
                'choices': [{'message': {'content': 'ok'}}],
                'usage': {'prompt_tokens': 4, 'completion_tokens': 2},
            }).encode()
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Content-Length', str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    with stub_upstream(responder) as (port, received):
        models = tmp_path / 'models.toml'
        models.write_text(
            '[nvidia]\ntag="openai/gpt-oss-120b"\nbackend="nvidia"\n'
            'free_tier=true\n'
            f'upstream="http://127.0.0.1:{port}"\n'
        )
        monkeypatch.setenv('NVIDIA_API_KEY', 'fake-nvidia-key')
        monkeypatch.setattr(runner, 'PROXY_PORT', free_port())
        script = write_script(tmp_path, 'nvidia_request.py', '''
import json, os, urllib.request
url = os.environ['EVAL_TEST_URL'] + '/v1/chat/completions'
body = json.dumps({'model': os.environ['EVAL_TEST_MODEL'], 'messages': [{'role': 'user', 'content': 'test'}], 'stream': False}).encode()
request = urllib.request.Request(url, body, {'Content-Type': 'application/json', 'Authorization': 'Bearer local-proxy-key'})
with urllib.request.urlopen(request, timeout=5) as response:
    response.read()
open('output.txt', 'w').write('READY')
''')
        adapter = fake_adapter(script)
        command = adapter.command

        def nvidia_command(prompt, entry, proxy_url):
            argv, env = command(prompt, entry, proxy_url)
            env.update(EVAL_TEST_MODEL=entry.tag, EVAL_TEST_URL=proxy_url)
            return argv, env

        adapter.command = nvidia_command
        monkeypatch.setattr(config, 'HARNESSES', {'fake': adapter})
        monkeypatch.setattr(runner, 'get_adapter', lambda *_: adapter)
        results = tmp_path / 'results.csv'
        assert runner.run(
            ['nvidia'], ['fake'], 'toy-pack', models_toml=models,
            tasks_dir=make_pack(tmp_path), results_path=results,
        ) == 0

    row = resultslog.read(results)[0]
    assert row['status'] == 'pass'
    assert row['backend_type'] == 'cloud'
    assert row['backend_name'] == 'nvidia'
    assert row['model_digest'] == 'fake-model-digest'
    assert received[0]['path'] == '/v1/models'
    assert received[0]['headers']['Authorization'] == 'Bearer fake-nvidia-key'
    assert received[1]['path'] == '/v1/chat/completions'
    assert received[1]['headers']['Authorization'] == 'Bearer fake-nvidia-key'


def test_nvidia_missing_key_skips_without_network(tmp_path, monkeypatch, capsys):
    models = tmp_path / 'models.toml'
    models.write_text('[nvidia]\ntag="openai/gpt-oss-120b"\nbackend="nvidia"\nfree_tier=true\n')
    monkeypatch.delenv('NVIDIA_API_KEY', raising=False)

    def unexpected(*args, **kwargs):
        raise AssertionError('started network activity')

    monkeypatch.setattr(runner, 'LoggingProxy', unexpected)
    results = tmp_path / 'rows.csv'
    assert runner.run(['nvidia'], ['pi'], 'toy-pack', models_toml=models,
                      tasks_dir=make_pack(tmp_path), results_path=results) == 0
    assert not results.exists()
    assert 'skip nvidia: missing NVIDIA_API_KEY' in capsys.readouterr().out


@pytest.mark.parametrize('tag,free_flag', [('vendor/paid', False), ('vendor/m:free', False), ('vendor/paid', True)])
def test_paid_or_unauthorized_route_is_rejected(tmp_path, tag, free_flag):
    models = tmp_path / 'models.toml'
    models.write_text(f'[cloud]\ntag="{tag}"\nbackend="openrouter"\nfree_tier={str(free_flag).lower()}\n')
    result = tmp_path / 'rows.csv'
    assert runner.run(['cloud'], ['pi'], 'toy-pack', models_toml=models,
                      tasks_dir=make_pack(tmp_path), results_path=result) == 1
    assert not result.exists()


def test_per_model_upstream_and_authorization(tmp_path, monkeypatch):
    import json
    import config
    import resultslog
    from test_runner import fake_adapter, write_script
    from test_proxy import stub_upstream, free_port

    def responder(handler):
        payload = json.dumps({'choices': [], 'usage': {'prompt_tokens': 1, 'completion_tokens': 2}}).encode()
        handler.send_response(200)
        handler.send_header('Content-Length', str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    with stub_upstream(responder) as (first, seen_a), stub_upstream(responder) as (second, seen_b):
        models = tmp_path / 'models.toml'
        text = ''
        for name, port, temperature in [('a', first, 0.2), ('b', second, 0.6)]:
            text += f'[{name}]\ntag="vendor/{name}:free"\nbackend="openrouter"\nfree_tier=true\n'
            text += f'upstream="http://127.0.0.1:{port}/api"\napi_key_env="EVAL_TEST_KEY_{name}"\ntemperature={temperature}\n'
            monkeypatch.setenv(f'EVAL_TEST_KEY_{name}', f'fake-{name}')
        models.write_text(text)
        monkeypatch.setattr(runner, 'PROXY_PORT', free_port())
        monkeypatch.setattr(runner, '_digest_map', lambda *args: {})
        script = write_script(tmp_path, 'request.py', '''
import json,os,urllib.request
body=json.dumps({"model":os.environ["EVAL_TEST_MODEL"],"messages":[],"stream":False}).encode()
r=urllib.request.Request(os.environ["EVAL_TEST_URL"]+"/v1/chat/completions",body,{"Content-Type":"application/json","Authorization":"Bearer dummy"})
with urllib.request.urlopen(r) as response:response.read()
open("output.txt","w").write("READY")
''')
        adapter = fake_adapter(script)
        old_command = adapter.command
        def command(prompt, entry, url):
            argv, env = old_command(prompt, entry, url)
            env.update(EVAL_TEST_MODEL=entry.tag, EVAL_TEST_URL=url)
            return argv, env
        adapter.command = command
        monkeypatch.setattr(config, 'HARNESSES', {'fake': adapter})
        monkeypatch.setattr(runner, 'get_adapter', lambda *args: adapter)
        path = tmp_path / 'rows.csv'
        assert runner.run(['a', 'b'], ['fake'], 'toy-pack', models_toml=models,
                          tasks_dir=make_pack(tmp_path), results_path=path) == 0
        rows = resultslog.read(path)
        assert [r['status'] for r in rows] == ['pass', 'pass']
        assert [r['temperature'] for r in rows] == [0.2, 0.6]
        assert seen_a[0]['path'] == seen_b[0]['path'] == '/api/v1/chat/completions'
        assert seen_a[0]['headers']['Authorization'] == 'Bearer fake-a'
        assert seen_b[0]['headers']['Authorization'] == 'Bearer fake-b'
