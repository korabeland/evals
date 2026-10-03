"""Settings are tested at the receiving HTTP endpoint, including tool replay."""
import json
from pathlib import Path
from proxy import LoggingProxy
from request_settings import native_request
from test_proxy import stub_upstream,call,free_port


def test_native_bridge_applies_settings_and_translates_tools():
    def responder(handler):
        body=(json.dumps({'message':{'content':'','thinking':'check','tool_calls':[{'function':{'name':'write','arguments':{'path':'out','content':'ok'}}}]},'done':False})+'\n'+json.dumps({'message':{'content':''},'done':True,'prompt_eval_count':12,'eval_count':7})+'\n').encode()
        handler.send_response(200);handler.send_header('Content-Length',str(len(body)));handler.end_headers();handler.wfile.write(body)
    with stub_upstream(responder) as (port,received):
        proxy=LoggingProxy(f'http://127.0.0.1:{port}',free_port())
        proxy.request_settings={'context_length':4096,'temperature':0.2,'thinking':False}
        proxy.start()
        try:
            status,body=call(proxy,path='/v1/chat/completions',body=json.dumps({'model':'m','messages':[{'role':'user','content':[{'type':'text','text':'hello'}]}],'tools':[],'stream':True}).encode())
            assert status==200
            sent=json.loads(received[0]['body']);assert received[0]['path']=='/api/chat'
            assert sent['options']=={'num_ctx':4096,'temperature':0.2} and sent['think'] is False
            assert sent['messages'][0]['content']=='hello'
            text=body.decode();assert 'reasoning_content' in text and 'call_0' in text and '[DONE]' in text
            snap=proxy.metrics.snapshot();assert (snap['prompt_tokens'],snap['completion_tokens'])==(12,7)
            assert proxy.applied_settings=={'context_length','temperature','thinking'}
        finally:proxy.stop()


def test_tool_arguments_are_objects_on_native_replay():
    obj={'model':'m','messages':[{'role':'assistant','content':None,'tool_calls':[{'id':'call_0','function':{'name':'bash','arguments':'{"command":"ls"}'}}]},{'role':'tool','content':'out','tool_call_id':'call_0'}]}
    translated=native_request(obj,{'context_length':1234})
    assert translated['messages'][0]['tool_calls'][0]['function']['arguments']=={'command':'ls'}
    assert translated['messages'][0]['content']==''
    assert translated['messages'][1]['tool_call_id']=='call_0'


def test_untouched_history_versions_and_tiers_never_pool():
    import report
    rows=[{'model_tag':'m','harness':'pi','task_pack':'coding-python','task_pack_version':str(v),'task':'create_file','status':status,'wall_time_s':10} for v,status in [(1,'pass'),(2,'fail')]]
    rows += [{'model_tag':'m','harness':'pi','task_pack':'coding-python-ladder','task_pack_version':'1','task':f't{i}_case','status':'pass','wall_time_s':30} for i in (1,2)]
    cells=report._aggregate(rows)['cells']
    assert len(cells)==4
    assert {(c['pack'],c['pack_version'],c['tier']) for c in cells}=={('coding-python','1','T0'),('coding-python','2','T0'),('coding-python-ladder','1','T1'),('coding-python-ladder','1','T2')}
    assert next(c for c in cells if c['pack']=='coding-python' and c['pack_version']=='2')['pass_fraction']==0


def test_seconds_per_pass_charges_failed_attempts():
    import report
    rows=[{'model_tag':'m','harness':'pi','status':'pass','wall_time_s':10}, {'model_tag':'m','harness':'pi','status':'fail','wall_time_s':50}]
    c=report._build_cell(('m','pi'),rows)
    assert c['seconds_per_pass']==60 and c['pass_fraction']==0.5
    assert c['interval'][0]<0.5<c['interval'][1]


def test_mlx_context_records_verified_default_instead_of_requested_value(monkeypatch, tmp_path):
    import runner
    from config import ModelEntry
    entry=ModelEntry('daily','daily','local',context_length=32768,temperature=0.7,thinking='medium')
    monkeypatch.setattr(runner.ollamaapi,'post_json',lambda *args,**kwargs:{'details':{'format':'safetensors'},'parameters':'num_ctx 64000\n','thinking':{'values':[False,True]}})
    monkeypatch.setattr(runner.ollamaapi,'fetch_json',lambda *args,**kwargs:{'models':[{'name':'daily:latest','context_length':64000}]})
    settings,defaults,notes=runner._runtime_settings(entry,'http://unused')
    assert settings=={'context_length':None,'temperature':0.7,'thinking':True}
    assert defaults=={'context_length':64000}
    assert notes==['context_override=not-applied:mlx-ignores-num_ctx,default=64000']
    sent=native_request({'model':'daily','messages':[]},settings)
    assert 'num_ctx' not in sent['options']


def test_gguf_context_is_sent_as_a_real_override(monkeypatch):
    import runner
    from config import ModelEntry
    monkeypatch.setattr(runner.ollamaapi,'post_json',lambda *args,**kwargs:{'details':{'format':'gguf'},'thinking':{'values':['low','medium','high']}})
    settings,defaults,notes=runner._runtime_settings(ModelEntry('m','m','local',context_length=4096,thinking='low'),'http://unused')
    assert settings['context_length']==4096 and settings['thinking']=='low'
    assert defaults=={} and notes==[]


def test_rejected_settings_are_not_logged_as_applied():
    def responder(handler):
        payload=b'{"error":"unsupported option"}'
        handler.send_response(400);handler.send_header('Content-Length',str(len(payload)));handler.end_headers();handler.wfile.write(payload)
    with stub_upstream(responder) as (port,_):
        proxy=LoggingProxy(f'http://127.0.0.1:{port}',free_port())
        proxy.request_settings={'temperature':0.7};proxy.start()
        try:
            assert call(proxy,path='/v1/chat/completions',body=b'{"model":"m","messages":[]}')[0]==400
            assert proxy.applied_settings==set()
        finally:proxy.stop()
