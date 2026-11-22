"""Fair retries use metadata, fake harnesses and a preserved Pi transcript only."""
import json
import io
from pathlib import Path

import pytest

import cli
import config
import report
import resultslog
import runner
from request_settings import native_request, anthropic_request
from test_runner import rig, fake_adapter, write_script, run_rig


@pytest.mark.parametrize('parameters,expected', [
    ('temperature 0.2\ntop_k 80\nrepeat_penalty 1.05\n',
     {'temperature': 0.2, 'top_k': 80, 'repeat_penalty': 1.05}),
    ('temperature 1\ntop_k 20\ntop_p 0.95\npresence_penalty 1.5\n',
     {'temperature': 1, 'top_k': 20, 'top_p': 0.95, 'presence_penalty': 1.5}),
    ('', {}),
])
@pytest.mark.parametrize('bridge', [native_request, anthropic_request])
def test_maker_sampling_replaces_harness_settings(monkeypatch, parameters, expected, bridge):
    monkeypatch.setattr(runner.ollamaapi, 'post_json', lambda *a, **k: {
        'parameters': parameters, 'details': {'format': 'gguf'},
        'thinking': {'values': [False, True]},
    })
    settings, _, notes = runner._runtime_settings(
        config.ModelEntry('m', 'm', 'local', thinking='on', context_length=32768), 'unused')
    sent = bridge({'model': 'm', 'messages': [], 'temperature': 0.7, 'top_p': 0.1, 'top_k': 5}, settings)
    assert sent['options'] == {**expected, 'num_ctx': 32768}
    assert sent['think'] is True
    assert not notes


def test_thinking_on_maps_to_true_for_mixed_boolean_and_level_models(monkeypatch):
    """Inkling 2 Mini lists [false, true, none, minimal, ..., max]; 'on' must send true, not raise."""
    monkeypatch.setattr(runner.ollamaapi, 'post_json', lambda *a, **k: {
        'parameters': '', 'details': {'format': 'gguf'},
        'thinking': {'values': [False, True, 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'],
                     'default': 'high'},
    })
    settings, _, _ = runner._runtime_settings(
        config.ModelEntry('m', 'm', 'local', thinking='on', context_length=32768), 'unused')
    assert settings['thinking'] is True


def test_inkling_registry_entry_matches_35b_setup():
    entry = config.load_models(runner.MODELS_TOML)['inkling-2-mini-64k']
    assert (entry.tag, entry.backend, entry.context_length, entry.max_tokens, entry.thinking) == (
        'inkling-2-mini:64k', 'local', 64000, 49152, 'on')


def test_registry_equal_context_explicit_thinking_and_ornith_card():
    models = config.load_models(runner.MODELS_TOML)
    for name in ('ornith-1.5-9b', 'qwen3.5-9b', 'qwen3.5-9b-mtp', 'lfm2.5-8b', 'qwen3.6-35b-a3b'):
        assert models[name].context_length == 64000
        assert models[name].thinking == ('off' if name == 'lfm2.5-8b' else 'on')
    assert models['qwen3.5-9b-mtp'].tag == 'qwen3.5:9b-mtp-nvfp4-64k'
    assert models['lfm2.5-8b'].temperature is None
    for name in ('qwen3.5-9b', 'qwen3.5-9b-mtp', 'qwen3.6-35b-a3b'):
        assert models[name].temperature == 0.6
        assert models[name].sampling == {'top_p': 0.95, 'top_k': 20, 'presence_penalty': 0.0}
    assert models['qwen3.5-9b'].tag == 'qwen3.5:9b-nvfp4-64k'
    assert models['ornith-1.5-9b'].temperature == 0.6
    assert models['ornith-1.5-9b'].sampling['presence_penalty'] == 0.0


@pytest.mark.parametrize('requested,expected', [('on', True), ('off', False)])
def test_boolean_thinking_request_is_explicit(monkeypatch, requested, expected):
    monkeypatch.setattr(runner.ollamaapi, 'post_json', lambda *a, **k: {'thinking': {'values': [False, True]}})
    settings, _, notes = runner._runtime_settings(config.ModelEntry('m','m','local',thinking=requested), 'unused')
    assert settings['thinking'] is expected
    assert notes == []


def test_preserved_lfm_transcript_never_called_tools(tmp_path):
    transcript = Path(__file__).parent / 'fixtures' / 'lfm-no-tools.jsonl'
    (tmp_path / 'harness_stdout.txt').write_text(transcript.read_text())
    assert runner._pi_used_tools(tmp_path) is False


@pytest.mark.parametrize('events,expected', [
    ([{'type': 'tool_execution_start'}, {'type':'agent_end'}], True),
    ([{'type':'message_end','message':{'role':'assistant','content':[{'type':'toolCall','name':'write'}]}}], True),
    ([{'type':'message_end','message':{'role':'assistant','content':[{'type':'text','text':'{"toolCall":"write"}'}]}}, {'type':'agent_end'}], False),
    ([{'type':'agent_start'}], None),
])
def test_pi_tool_detection_uses_events_not_text(tmp_path, events, expected):
    (tmp_path / 'harness_stdout.txt').write_text('\n'.join(json.dumps(e) for e in events))
    assert runner._pi_used_tools(tmp_path) is expected


@pytest.mark.parametrize('artifact,tool,expected', [
    (None, False, 'no_tool_calls'), (None, True, 'no_artifact'),
    ('WRONG', False, 'no_tool_calls'), ('READY', False, 'no_tool_calls'),
    ('WRONG', True, 'wrong_answer'), ('READY', True, None),
])
def test_runner_failure_taxonomy(rig, artifact, tool, expected):
    events = ([{'type':'tool_execution_start'}] if tool else []) + [{'type':'agent_end'}]
    script = write_script(rig.tmp_path, 'fake_pi.py',
                          'print(' + repr('\n'.join(json.dumps(e) for e in events)) + ')\n' +
                          (f'open("output.txt","w").write({artifact!r})\n' if artifact else ''))
    rig.adapters['pi'] = fake_adapter(script)
    assert run_rig(rig, ['pi']) == 0
    assert resultslog.read(rig.results_path)[0]['failure_reason'] == expected


def test_long_time_pass_records_limits_and_separates_report(rig, monkeypatch):
    pack_dir = rig.tasks_dir / 'toy_pack'
    (pack_dir / 'pack.toml').write_text('id="coding-python-ladder"\nversion="1"\n')
    template = (pack_dir / 'toy_task' / 'task.toml').read_text()
    for task_id in ('t1_fake', 't2_fake'):
        path = pack_dir / task_id
        path.mkdir()
        (path / 'task.toml').write_text(template.replace('id = "toy"', f'id = "{task_id}"') + 'agent_timeout_s=240\n')
        (path / 'prompt.md').write_text('test')
        (path / 'grade.py').write_text((pack_dir / 'toy_task' / 'grade.py').read_text())
    rig.adapters['fake'] = fake_adapter(write_script(rig.tmp_path,'pass.py',''))
    limits = []
    def harness(argv, env, ws, timeout, codes, on_process_exit):
        limits.append(timeout)
        (ws / 'output.txt').write_text('READY')
        on_process_exit('ok')
        return 'ok', ''
    monkeypatch.setattr(runner, '_run_harness', harness)
    kwargs = dict(models_toml=rig.models_toml, tasks_dir=rig.tasks_dir, results_path=rig.results_path)
    assert runner.run(['toy-model'], ['fake'], 'coding-python-ladder', task='t1_fake', **kwargs) == 0
    assert runner.run(['toy-model'], ['fake'], 'coding-python-ladder', long_time_pass=True, **kwargs) == 0
    assert runner.run(['toy-model'], ['fake'], 'coding-python-ladder', long_time_pass=True,
                      long_time_limit=1200, **kwargs) == 0
    assert runner.run(['toy-model'], ['fake'], 'coding-python-ladder', long_time_pass=True,
                      long_time_limit=600, t1_agent_timeout_s=720, **kwargs) == 0
    assert limits == [240, 600, 1200, 720]
    rows = resultslog.read(rig.results_path)
    assert [r['task'] for r in rows] == ['t1_fake', 't1_fake', 't1_fake', 't1_fake']
    for row, limit in zip(rows[1:3], (600, 1200)):
        metadata = json.loads(row['sampling_params'])
        assert metadata['pass'] == 'long-time-t1'
        assert metadata['agent_timeouts'] == {'toy': 600, 't1_fake': limit, 't2_fake': 240}
        assert f';pass=long-time-t1;agent-limit={limit}' in row['condition']
    final_metadata = json.loads(rows[3]['sampling_params'])
    assert final_metadata['agent_timeouts']['t1_fake'] == 720
    assert final_metadata['overrides'] == {'t1_agent_timeout_s': 720}
    assert ';pass=long-time-t1;agent-limit=720;t1-agent-timeout=720' in rows[3]['condition']
    assert len(report._aggregate(rows)['cells']) == 4


@pytest.mark.parametrize('extra,expected', [([], None), (['--long-time-limit', '1200'], 1200)])
def test_cli_exposes_long_time_pass(monkeypatch, extra, expected):
    seen = {}
    monkeypatch.setattr(cli.runner, 'run', lambda **kwargs: seen.update(kwargs) or 0)
    assert cli.main(['run','--model','m','--harness','pi','--pack','coding-python-ladder','--long-time-pass'] + extra) == 0
    assert seen['long_time_pass'] is True
    assert seen['long_time_limit'] == expected



@pytest.mark.parametrize('value', ['0', '-1', '1.5', 'abc'])
def test_cli_rejects_invalid_long_time_limit(value, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(['run', '--model', 'm', '--harness', 'pi', '--pack', 'coding-python-ladder',
                  '--long-time-pass', '--long-time-limit', value])
    assert exc.value.code == 2
    error = capsys.readouterr().err
    assert '--long-time-limit' in error
    assert 'positive integer' in error


@pytest.mark.parametrize('long_pass,limit,error', [
    (False, 1200, '--long-time-limit requires --long-time-pass'),
    (True, 0, '--long-time-limit must be a positive integer'),
    (True, -1, '--long-time-limit must be a positive integer'),
    (True, 1.5, '--long-time-limit must be a positive integer'),
    (True, '1200', '--long-time-limit must be a positive integer'),
    (True, True, '--long-time-limit must be a positive integer'),
])
def test_runner_rejects_invalid_long_time_limit_before_execution(rig, capsys, long_pass, limit, error):
    assert runner.run(['toy-model'], ['pi'], 'toy-pack', long_time_pass=long_pass,
                      long_time_limit=limit, models_toml=rig.models_toml,
                      tasks_dir=rig.tasks_dir, results_path=rig.results_path) == 1
    assert error in capsys.readouterr().err
    assert not rig.results_path.exists()

def test_long_time_pass_rejects_other_packs_before_execution(rig):
    assert runner.run(['toy-model'], ['pi'], 'toy-pack', long_time_pass=True,
                      models_toml=rig.models_toml, tasks_dir=rig.tasks_dir, results_path=rig.results_path) == 1
    assert not rig.results_path.exists()


def test_report_keeps_old_failures_and_new_reason():
    rows = [{'model_tag':'m','harness':'pi','status':'fail','failure_reason':reason}
            for reason in ('no_artifact','no_tool_calls','wrong_answer','timeout')]
    cell = report._build_cell(('m','pi'),rows)
    assert cell['failures'] == {r['failure_reason']:1 for r in rows}
    assert report._cell_to_json(cell)['failures'] == cell['failures']


@pytest.mark.parametrize('path', ['/v1/chat/completions', '/api/chat'])
def test_mlx_limit_reaches_backend_without_claiming_application(path):
    import urllib.request
    from proxy import LoggingProxy
    from test_proxy import free_port, stub_upstream
    def respond(handler):
        payload = json.dumps({'message': {'content':'ready'}, 'done':True,
                              'prompt_eval_count':1,'eval_count':1}).encode()
        handler.send_response(200)
        handler.send_header('Content-Length',str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)
    with stub_upstream(respond) as (port, received):
        proxy = LoggingProxy(f'http://127.0.0.1:{port}', free_port())
        proxy.native_settings = True
        proxy.unsupported_settings = {'context_length'}
        proxy.request_settings = {'context_length':32768, 'thinking':True,
                                  'sampling':{'temperature':0.2,'top_k':80}, 'temperature':0.2}
        proxy.start()
        try:
            req = urllib.request.Request(f'http://127.0.0.1:{proxy.port}{path}',
                json.dumps({'model':'m','messages':[],'stream':False,'temperature':0.7,
                            'options':{'temperature':0.7,'top_k':5}}).encode(),
                {'Content-Type':'application/json'})
            with urllib.request.urlopen(req, timeout=5) as response:
                response.read()
            sent = json.loads(received[0]['body'])
            assert sent['options'] == {'num_ctx':32768,'temperature':0.2,'top_k':80}
            assert sent['think'] is True
            assert 'context_length' not in proxy.applied_settings
            assert 'thinking' in proxy.applied_settings
        finally:
            proxy.stop()


def test_timeout_stays_timeout_even_without_tools(rig, monkeypatch):
    rig.adapters['pi'] = fake_adapter(write_script(rig.tmp_path,'noop.py',''))
    def timeout(argv, env, ws, limit, codes, on_process_exit):
        (ws / 'harness_stdout.txt').write_text('{"type":"agent_end"}\n')
        on_process_exit('timeout')
        return 'timeout',''
    monkeypatch.setattr(runner,'_run_harness',timeout)
    assert run_rig(rig,['pi']) == 0
    assert resultslog.read(rig.results_path)[0]['failure_reason'] == 'timeout'


def test_resolved_maker_values_are_in_each_row(rig, monkeypatch):
    rig.models_toml.write_text('["toy-model"]\ntag="toy-model"\nbackend="local"\nthinking="on"\ncontext_length=32768\n')
    monkeypatch.setattr(runner.ollamaapi,'post_json',lambda *a,**k:{
        'details':{'format':'gguf'}, 'parameters':'temperature 0.2\ntop_k 80\nrepeat_penalty 1.05\n',
        'thinking':{'values':[False,True]}})
    rig.adapters['fake'] = fake_adapter(write_script(rig.tmp_path,'ready.py','open("output.txt","w").write("READY")'))
    assert run_rig(rig,['fake'],reps=2) == 0
    for row in resultslog.read(rig.results_path):
        metadata = json.loads(row['sampling_params'])
        assert metadata['effective']['sampling'] == {'temperature':0.2,'top_k':80,'repeat_penalty':1.05}
        assert metadata['effective']['thinking'] is True
        assert metadata['sampling_source'] == 'ollama-model-parameters'


def test_reports_separate_changed_sampling():
    base = {'model_tag':'m','harness':'pi','status':'pass','task':'t1_fake','task_pack':'coding-python-ladder'}
    rows = [{**base,'sampling_params':json.dumps({'effective':{'sampling':{'top_k':k}}})} for k in (20,80)]
    assert len(report._aggregate(rows)['cells']) == 2


@pytest.mark.parametrize('text,expected', [('',None), ('not json',None), ('{"type":"agent_start"}',None)])
def test_missing_or_invalid_transcript_stays_unknown(tmp_path, text, expected):
    (tmp_path / 'harness_stdout.txt').write_text(text)
    assert runner._pi_used_tools(tmp_path) is expected


@pytest.mark.parametrize('sampling', ['{top_p=true}', '{unknown=1}', '{top_p=inf}'])
def test_invalid_sampling_is_rejected(tmp_path, sampling):
    path = tmp_path / 'models.toml'
    path.write_text('[m]\ntag="m"\nbackend="local"\nsampling=' + sampling)
    with pytest.raises(config.ConfigError, match='sampling'):
        config.load_models(path)


def test_report_counts_historical_missing_failure_reasons():
    rows = [{'model_tag':'m','harness':'pi','status':'fail','failure_reason':None}]
    assert report._build_cell(('m','pi'), rows)['failures'] == {'unspecified':1}


@pytest.mark.parametrize('name,metadata,thinking', [
    ('ornith-1.5-9b', {'details': {'format': 'gguf'}, 'parameters': None,
                       'thinking': None, 'capabilities': ['tools', 'thinking']}, True),
    ('lfm2.5-8b', {'details': {'format': 'gguf'}, 'parameters': 'temperature 0.2\ntop_k 80\n',
                   'thinking': {'values': [False]}}, False),
    ('qwen3.5-9b-mtp', {'details': {'format': 'safetensors'},
                        'parameters': 'num_ctx 64000\ntemperature 1\ntop_p 0.95\ntop_k 20\npresence_penalty 1.5\n',
                        'thinking': {'values': [False, True]}}, True),
    ('qwen3.6-35b-a3b', {'details': {'format': 'safetensors'},
                        'parameters': 'num_ctx 64000\ntemperature 1\ntop_p 0.95\ntop_k 20\npresence_penalty 1.5\n',
                        'thinking': {'values': [False, True]}}, True),
    ('qwen3.5-9b', {'details': {'format': 'safetensors'},
                        'parameters': 'num_ctx 64000\ntemperature 1\ntop_p 0.95\ntop_k 20\npresence_penalty 1.5\n',
                        'thinking': {'values': [False, True]}}, True),
    ('toy-ollama-params', {'details': {'format': 'safetensors'},
                        'parameters': 'num_ctx 64000\ntemperature 0.9\ntop_p 0.8\ntop_k 40\npresence_penalty 1.0\n',
                        'thinking': {'values': [False, True]}}, True),
])
@pytest.mark.parametrize('path', ['/api/chat', '/api/generate', '/v1/chat/completions', '/v1/messages'])
def test_registry_settings_reach_backend_and_result_rows(rig, monkeypatch, name, metadata, thinking, path):
    from proxy import LoggingProxy
    from test_proxy import free_port, stub_upstream

    def respond(handler):
        payload = metadata if handler.path == '/api/show' else (
            {'message': {'content': 'READY'}, 'done': True, 'prompt_eval_count': 1, 'eval_count': 1}
            if handler.path in ('/api/chat', '/api/generate') else {
                'models': []})
        body = json.dumps(payload).encode()
        handler.send_response(200)
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    if name == 'toy-ollama-params':
        rig.models_toml.write_text('["toy-ollama-params"]\ntag="toy:latest"\nbackend="local"\ncontext_length=64000\nthinking="on"\n')
    else:
        rig.models_toml.write_text(runner.MODELS_TOML.read_text())
    script = write_script(rig.tmp_path, 'settings_client.py', '''
import json, os, urllib.request
request = urllib.request.Request(os.environ['TEST_SETTINGS_URL'],
    json.dumps({'model': os.environ['TEST_SETTINGS_MODEL'], 'messages': [],
                'prompt': 'test', 'stream': False, 'max_tokens': 100,
                'temperature': 0.7, 'top_p': 0.1, 'top_k': 5,
                'options': {'temperature': 0.7, 'top_p': 0.1, 'top_k': 5,
                            'presence_penalty': 2.0}}).encode(), {'Content-Type': 'application/json'})
with urllib.request.urlopen(request, timeout=5) as response:
    response.read()
open('output.txt', 'w').write('READY')
''')
    adapter = fake_adapter(script)
    command = adapter.command
    def routed_command(prompt, entry, url):
        argv, env = command(prompt, entry, url)
        env.update(TEST_SETTINGS_URL=url + path, TEST_SETTINGS_MODEL=entry.tag)
        return argv, env
    adapter.command = routed_command
    rig.adapters['fake'] = adapter
    monkeypatch.setattr(runner, 'LoggingProxy', LoggingProxy)
    monkeypatch.setattr(runner, 'PROXY_PORT', free_port())
    monkeypatch.setattr(runner, '_memory_preflight', lambda *a: None)
    with stub_upstream(respond) as (port, received):
        monkeypatch.setattr(runner, 'PROXY_UPSTREAM', f'http://127.0.0.1:{port}')
        assert runner.run([name], ['fake'], 'toy-pack', models_toml=rig.models_toml,
                          tasks_dir=rig.tasks_dir, results_path=rig.results_path) == 0
    sent = [json.loads(r['body']) for r in received if r['path'] in ('/api/chat', '/api/generate')]
    assert len(sent) == 1
    assert sent[0]['options']['num_ctx'] == 64000
    assert sent[0]['think'] is thinking
    row = resultslog.read(rig.results_path)[0]
    assert row['status'] == 'pass'
    assert row['context_length'] == 64000
    assert row['thinking'] == ('on' if thinking else 'off')
    settings = json.loads(row['sampling_params'])
    assert settings['effective']['thinking'] is thinking
    if name.startswith('qwen'):
        expected = {'temperature': 0.6, 'top_p': 0.95, 'top_k': 20, 'presence_penalty': 0.0}
        assert {key: sent[0]['options'][key] for key in expected} == expected
        assert settings['effective']['sampling'] == expected
        assert row['temperature'] == expected['temperature']
        assert settings['sampling_source'] == 'registry'
    if name == 'toy-ollama-params':
        assert settings['sampling_source'] == 'ollama-model-parameters'
        assert sent[0]['options']['temperature'] == 0.9
    if metadata['details']['format'] == 'safetensors':
        assert 'context_enforcement=unconfirmed:model-parameter' in row['condition']


@pytest.mark.parametrize('parameter,resident', [(64000, 131072), (131072, None), (None, None)])
def test_mismatched_or_unknown_mlx_context_stops_before_harness(rig, monkeypatch, parameter, resident):
    rig.models_toml.write_text('["toy-model"]\ntag="toy-model:latest"\nbackend="local"\ncontext_length=64000\nthinking="on"\n')
    monkeypatch.setattr(runner.ollamaapi, 'post_json', lambda *a, **k: {
        'details': {'format': 'safetensors'}, 'thinking': {'values': [False, True]},
        'parameters': f'num_ctx {parameter}\n' if parameter else None})
    monkeypatch.setattr(runner.ollamaapi, 'fetch_json', lambda *a, **k: {
        'models': [{'name': 'toy-model:latest', 'context_length': resident}] if resident else []})
    rig.adapters['fake'] = fake_adapter('unused')
    assert run_rig(rig, ['fake']) == 0
    row = resultslog.read(rig.results_path)[0]
    assert row['status'] == 'error'
    assert 'does not match requested 64000' in row['failure_reason']
    assert rig.created == []


@pytest.mark.parametrize('metadata', [
    {'thinking': {'values': [False]}}, {'thinking': None, 'capabilities': ['tools']},
    None,
])
def test_unresolved_thinking_stops_before_harness(rig, monkeypatch, metadata):
    rig.models_toml.write_text('["toy-model"]\ntag="toy-model"\nbackend="local"\nthinking="on"\n')
    def show(*a, **k):
        if metadata is None:
            raise OSError('metadata unavailable')
        return metadata
    monkeypatch.setattr(runner.ollamaapi, 'post_json', show)
    rig.adapters['fake'] = fake_adapter('unused')
    assert run_rig(rig, ['fake']) == 0
    assert resultslog.read(rig.results_path)[0]['status'] == 'error'
    assert rig.created == []


def test_seeded_edit_code_without_tools_is_classified_separately(rig):
    transcript = (Path(__file__).parent / 'fixtures' / 'lfm-no-tools.jsonl').read_text()
    rig.adapters['pi'] = fake_adapter(write_script(rig.tmp_path, 'no_tools.py', f'print({transcript!r}, end="")'))
    assert runner.run(['toy-model'], ['pi'], 'coding-python', task='edit_code',
                      models_toml=rig.models_toml, tasks_dir=runner.TASKS_DIR,
                      results_path=rig.results_path) == 0
    row = resultslog.read(rig.results_path)[0]
    assert row['status'] == 'fail'
    assert row['failure_reason'] == 'no_tool_calls'
    ws = Path(row['notes'])
    assert (ws / 'calc.py').is_file()
    assert json.loads((ws / 'grader_stdout.txt').read_text())['failure_reason'] == 'wrong_answer'


def test_no_tool_calls_keeps_completed_grade_duration(rig, monkeypatch):
    rig.adapters['pi'] = fake_adapter(
        write_script(rig.tmp_path, 'noop.py', 'print(\'{"type":"agent_end"}\')')
    )
    monkeypatch.setattr(
        runner.grading,
        'grade',
        lambda *a: runner.Verdict('pass', '', 12.34),
    )

    assert run_rig(rig, ['pi']) == 0

    row = resultslog.read(rig.results_path)[0]
    assert row['failure_reason'] == 'no_tool_calls'
    assert json.loads(row['sampling_params'])['grade_duration_s'] == 12.34


@pytest.mark.parametrize('status,reason', [('error', 'grader_crash'), ('fail', 'timeout')])
def test_zero_tools_preserves_grader_infrastructure_and_timeout(rig, monkeypatch, status, reason):
    rig.adapters['pi'] = fake_adapter(write_script(rig.tmp_path, 'no_tools.py', 'print(\'{"type":"agent_end"}\')'))
    monkeypatch.setattr(runner.grading, 'grade', lambda *a: runner.Verdict(status, reason))
    assert run_rig(rig, ['pi']) == 0
    row = resultslog.read(rig.results_path)[0]
    assert (row['status'], row['failure_reason']) == (status, reason)


def test_report_failure_summaries_follow_their_measurement(tmp_path):
    path = tmp_path / 'results.csv'
    variants = [
        ('coding-python-ladder', 't1_fake', 'standard', 240, 20, 'timeout'),
        ('coding-python-ladder', 't1_fake', 'long-time', 600, 20, 'no_tool_calls'),
        ('coding-python-ladder', 't1_fake', 'standard', 240, 80, 'wrong_answer'),
        ('coding-python-ladder', 't2_fake', 'standard', 600, 20, 'no_artifact'),
        ('coding-python', 'edit_code', 'standard', 240, 20, 'crash'),
        ('coding-python-ladder', 't1_fake', 'no-failures', 240, 20, None),
    ]
    for pack, task, condition, timeout, top_k, reason in variants:
        resultslog.append(path, {
            'model_tag': 'm', 'harness': 'pi', 'task_pack': pack, 'task_pack_version': '1',
            'task': task, 'condition': condition, 'status': 'fail' if reason else 'pass',
            'failure_reason': reason, 'sampling_params': json.dumps({
                'agent_timeouts': {task: timeout}, 'effective': {'sampling': {'top_k': top_k}}})})
    output = io.StringIO()
    assert report.run(path=path, out=output) == 0
    lines = output.getvalue().splitlines()
    for pack, task, condition, timeout, top_k, reason in variants:
        index = next(i for i, line in enumerate(lines) if line.startswith('m ') and
                     f'{pack}/1 {report.tier_for({"task": task, "task_pack": pack})} {condition} ' in line and
                     f'"top_k": {top_k}' in line)
        assert f'"{task}": {timeout}' in lines[index]
        if reason:
            assert lines[index + 1] == f'  failures: {reason}=1'
        else:
            assert index + 1 == len(lines) or not lines[index + 1].startswith('  failures:')
