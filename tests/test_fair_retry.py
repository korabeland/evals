"""Fair retries use metadata, fake harnesses and a preserved Pi transcript only."""
import json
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


def test_registry_equal_context_explicit_thinking_and_ornith_card():
    models = config.load_models(runner.MODELS_TOML)
    for name in ('ornith-1.5-9b', 'qwen3.5-9b-mtp', 'lfm2.5-8b', 'qwen3.6-35b-a3b'):
        assert models[name].context_length == 32768
        assert models[name].thinking == 'on'
    assert models['lfm2.5-8b'].temperature is None
    assert models['qwen3.5-9b-mtp'].temperature is None
    assert models['ornith-1.5-9b'].temperature == 0.6
    assert models['ornith-1.5-9b'].sampling['presence_penalty'] == 0.0


@pytest.mark.parametrize('requested,expected', [('on', True), ('off', False), ('typo', None)])
def test_boolean_thinking_request_is_explicit(monkeypatch, requested, expected):
    monkeypatch.setattr(runner.ollamaapi, 'post_json', lambda *a, **k: {'thinking': {'values': [False, True]}})
    settings, _, notes = runner._runtime_settings(config.ModelEntry('m','m','local',thinking=requested), 'unused')
    assert settings['thinking'] is expected
    assert ('thinking_override=not-applied:unsupported-level' in notes) == (expected is None)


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
    ('WRONG', False, 'wrong_answer'), ('READY', False, None),
])
def test_runner_failure_taxonomy(rig, artifact, tool, expected):
    events = ([{'type':'tool_execution_start'}] if tool else []) + [{'type':'agent_end'}]
    script = write_script(rig.tmp_path, 'fake_pi.py',
                          'print(' + repr('\n'.join(json.dumps(e) for e in events)) + ')\n' +
                          (f'open("output.txt","w").write({artifact!r})\n' if artifact else ''))
    rig.adapters['pi'] = fake_adapter(script)
    assert run_rig(rig, ['pi']) == 0
    assert resultslog.read(rig.results_path)[0]['failure_reason'] == expected


def test_long_time_pass_filters_t1_records_600_and_separates_report(rig, monkeypatch):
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
    def harness(argv, env, ws, timeout, codes):
        limits.append(timeout)
        (ws / 'output.txt').write_text('READY')
        return 'ok', ''
    monkeypatch.setattr(runner, '_run_harness', harness)
    kwargs = dict(models_toml=rig.models_toml, tasks_dir=rig.tasks_dir, results_path=rig.results_path)
    assert runner.run(['toy-model'], ['fake'], 'coding-python-ladder', task='t1_fake', **kwargs) == 0
    assert runner.run(['toy-model'], ['fake'], 'coding-python-ladder', long_time_pass=True, **kwargs) == 0
    assert limits == [240, 600]
    rows = resultslog.read(rig.results_path)
    assert [r['task'] for r in rows] == ['t1_fake', 't1_fake']
    assert json.loads(rows[1]['sampling_params'])['pass'] == 'long-time-t1'
    assert len(report._aggregate(rows)['cells']) == 2


def test_cli_exposes_long_time_pass(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli.runner, 'run', lambda **kwargs: seen.update(kwargs) or 0)
    assert cli.main(['run','--model','m','--harness','pi','--pack','coding-python-ladder','--long-time-pass']) == 0
    assert seen['long_time_pass'] is True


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
    def timeout(argv, env, ws, limit, codes):
        (ws / 'harness_stdout.txt').write_text('{"type":"agent_end"}\n')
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
