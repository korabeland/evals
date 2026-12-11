import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])

import json,tempfile,subprocess
from app import MemoryJournal,DiskJournal,replay
with tempfile.TemporaryDirectory() as temp:
    p=Path(temp)/'events.json'
    assert DiskJournal(p).read()==[] and not p.exists()
    for method,arg in [('append',{'key':'','delta':1}),('read',-1),('checkpoint',1)]:
        try:getattr(DiskJournal(p),method)(arg)
        except ValueError:pass
        else:raise AssertionError((method,arg))
        assert not p.exists() and DiskJournal(p).read()==[]
    for journal in [MemoryJournal(),DiskJournal(p)]:
        reference=[]
        for i in range(1,51):
            event={'key':f'k{i%3}','delta':i-20};saved=event.copy()
            assert journal.append(event)==i;event['delta']=999
            reference.append({'id':i,'event':saved})
            assert journal.read(i-2 if i>1 else 0)==reference[max(0,i-2):]
        rows=journal.read();rows[0]['event']['delta']=10000;assert journal.read()==reference
        journal.checkpoint(25);assert journal.read()==reference[25:]
        journal.checkpoint(20);assert journal.read()==reference[25:]
        assert journal.append({'key':'z','delta':1})==51
        before=journal.read()
        before_bytes=p.read_bytes() if isinstance(journal,DiskJournal) else None
        for bad in [{'key':'','delta':1},{'key':'x','delta':True},{'key':'x','delta':1.5},{'key':'x','delta':1,'extra':2},None]:
            try:journal.append(bad)
            except ValueError:pass
            else:raise AssertionError(bad)
            assert journal.read()==before
            if isinstance(journal,DiskJournal):
                assert p.read_bytes()==before_bytes and DiskJournal(p).read()==before
        for method,args in [('read',[-1,True,1.5]),('checkpoint',[-1,True,1.5,52])]:
            for arg in args:
                try:getattr(journal,method)(arg)
                except ValueError:pass
                else:raise AssertionError(arg)
                assert journal.read()==before
                if isinstance(journal,DiskJournal):
                    assert p.read_bytes()==before_bytes and DiskJournal(p).read()==before
        journal.checkpoint(51);assert journal.read()==[];assert journal.append({'key':'n','delta':2})==52
    a=DiskJournal(p);b=DiskJournal(p);assert a.append({'key':'a','delta':1})==53;assert b.append({'key':'b','delta':2})==54
    assert [e['id'] for e in DiskJournal(p).read()]==[52,53,54]
    data=json.loads(p.read_text());assert data['floor']==51 and data['next_id']==55
    r=subprocess.run([sys.executable,'-m','app.cli',str(p)],capture_output=True,text=True)
    assert r.returncode==0 and json.loads(r.stdout)=={'n':2,'a':1,'b':2}
    valid=p.read_bytes();DiskJournal(p).read();assert p.read_bytes()==valid
    rows=[{'id':52,'event':{'key':'n','delta':2}},
          {'id':53,'event':{'key':'a','delta':1}},
          {'id':54,'event':{'key':'b','delta':2}}]
    assert a.read()==b.read()==rows
    assert a.read(52)==b.read(52)==rows[1:]
    assert p.read_bytes()==valid
    a.checkpoint(53);assert b.read()==rows[2:]
    data=json.loads(p.read_text());assert (data['floor'],data['next_id'],data['events'])==(53,55,rows[2:])
    assert b.append({'key':'c','delta':3})==55
    rows=rows[2:]+[{'id':55,'event':{'key':'c','delta':3}}]
    b.checkpoint(52);assert a.read()==rows
    data=json.loads(p.read_text());assert (data['floor'],data['next_id'],data['events'])==(53,56,rows)
    a.checkpoint(54);assert b.read()==rows[1:]
    data=json.loads(p.read_text());assert (data['floor'],data['next_id'],data['events'])==(54,56,rows[1:])
    b.checkpoint(55);assert a.read()==[]
    assert a.append({'key':'d','delta':4})==56
    rows=[{'id':56,'event':{'key':'d','delta':4}}]
    assert a.read()==b.read()==DiskJournal(p).read()==rows
    data=json.loads(p.read_text());assert (data['floor'],data['next_id'],data['events'])==(55,57,rows)
    r=subprocess.run([sys.executable,'-m','app.cli',str(p)],capture_output=True,text=True)
    assert r.returncode==0 and json.loads(r.stdout)=={'d':4}
    c=DiskJournal(p);assert c.read()==rows
    assert a.append({'key':'e','delta':5})==57
    assert a.append({'key':'f','delta':6})==58
    b.checkpoint(57)
    rows=[{'id':58,'event':{'key':'f','delta':6}}]
    assert a.read()==b.read()==c.read()==DiskJournal(p).read()==rows
    data=json.loads(p.read_text());assert (data['floor'],data['next_id'],data['events'])==(57,59,rows)
    assert b.append({'key':'g','delta':7})==59
    c.checkpoint(58)
    rows=[{'id':59,'event':{'key':'g','delta':7}}]
    assert a.read()==b.read()==c.read()==DiskJournal(p).read()==rows
    data=json.loads(p.read_text());assert (data['floor'],data['next_id'],data['events'])==(58,60,rows)
    before_bytes=p.read_bytes()
    try:c.checkpoint(60)
    except ValueError:pass
    else:raise AssertionError(60)
    assert p.read_bytes()==before_bytes and a.read()==b.read()==c.read()==DiskJournal(p).read()==rows
    bad_states=[]
    for next_id in [True,0,-1,1.5,'3',None]:
        bad_states.append({'next_id':next_id,'floor':0,'events':[]})
    for floor in [True,-1,0.5,'0',None,3,4]:
        bad_states.append({'next_id':3,'floor':floor,'events':[]})
    for events in [None,{},'events']:
        bad_states.append({'next_id':3,'floor':0,'events':events})
    for ids,floor in [([True],0),([1.5],0),(['1'],0),([None],0),([0],0),([-1],0),
                      ([1],1),([3],0),([4],0),([2,1],0),([1,1],0)]:
        bad_states.append({'next_id':3,'floor':floor,'events':[
            {'id':identity,'event':{'key':'x','delta':1}} for identity in ids]})
    for row in [None,[],{}, {'id':1}, {'event':{'key':'x','delta':1}},
                {'id':1,'event':{'key':'x','delta':1},'extra':2}]:
        bad_states.append({'next_id':3,'floor':0,'events':[row]})
    bad_events=[None,[],{}, {'key':'x'}, {'delta':1}, {'key':'x','delta':1,'extra':2}]
    bad_events.extend({'key':key,'delta':1} for key in ['',True,1,None,[]])
    bad_events.extend({'key':'x','delta':delta} for delta in [True,1.5,'1',None])
    for event in bad_events:
        bad_states.append({'next_id':3,'floor':0,'events':[{'id':1,'event':event}]})
    for bad in ['{','{}',*[json.dumps(state) for state in bad_states]]:
        before=bad.encode();p.write_bytes(before)
        for method,args in [('read',()),('append',({'key':'valid','delta':1},)),('checkpoint',(0,))]:
            try:getattr(DiskJournal(p),method)(*args)
            except ValueError:pass
            else:raise AssertionError((method,bad))
            assert p.read_bytes()==before

import os
from contextlib import ExitStack
from unittest.mock import patch
for method,arg in [('append',{'key':'new','delta':2}),('checkpoint',1)]:
    with tempfile.TemporaryDirectory() as temp:
        path=Path(temp)/'atomic.json';journal=DiskJournal(path)
        journal.append({'key':'old','delta':1});journal.append({'key':'other','delta':3})
        before=path.read_bytes();before_rows=journal.read();operations=(os.replace,os.rename)
        aliases=[(module,name) for module_name,module in list(sys.modules.items())
                 if module_name=='app' or module_name.startswith('app.')
                 for name,value in list(vars(module).items())
                 if any(value is operation for operation in operations)]
        with ExitStack() as patches:
            for owner,name in [(os,'replace'),(os,'rename'),*aliases]:
                patches.enter_context(patch.object(owner,name,side_effect=OSError('simulated replacement failure')))
            try:getattr(journal,method)(arg)
            except OSError:pass
            else:raise AssertionError(f'{method} did not use atomic replacement')
        assert path.read_bytes()==before and journal.read()==before_rows and DiskJournal(path).read()==before_rows
        if method=='append':
            assert journal.append(arg)==3;floor=0;ids=[1,2,3]
        else:
            journal.checkpoint(arg);assert [e['id'] for e in journal.read()]==[2]
            assert journal.append({'key':'new','delta':2})==3;floor=1;ids=[2,3]
        assert [e['id'] for e in DiskJournal(path).read()]==ids
        data=json.loads(path.read_text());assert (data['floor'],data['next_id'])==(floor,4)
