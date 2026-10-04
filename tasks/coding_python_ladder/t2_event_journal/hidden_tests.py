import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])

import json,tempfile,subprocess
from app import MemoryJournal,DiskJournal,replay
with tempfile.TemporaryDirectory() as temp:
    p=Path(temp)/'events.json'
    assert DiskJournal(p).read()==[] and not p.exists()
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
        for bad in [{'key':'','delta':1},{'key':'x','delta':True},{'key':'x','delta':1.5},{'key':'x','delta':1,'extra':2},None]:
            try:journal.append(bad)
            except ValueError:pass
            else:raise AssertionError(bad)
            assert journal.read()==before
        for method,args in [('read',[-1,True,1.5]),('checkpoint',[-1,True,1.5,52])]:
            for arg in args:
                try:getattr(journal,method)(arg)
                except ValueError:pass
                else:raise AssertionError(arg)
        journal.checkpoint(51);assert journal.read()==[];assert journal.append({'key':'n','delta':2})==52
    a=DiskJournal(p);b=DiskJournal(p);assert a.append({'key':'a','delta':1})==53;assert b.append({'key':'b','delta':2})==54
    assert [e['id'] for e in DiskJournal(p).read()]==[52,53,54]
    data=json.loads(p.read_text());assert data['floor']==51 and data['next_id']==55
    r=subprocess.run([sys.executable,'-m','app.cli',str(p)],capture_output=True,text=True)
    assert r.returncode==0 and json.loads(r.stdout)=={'n':2,'a':1,'b':2}
    valid=p.read_bytes();DiskJournal(p).read();assert p.read_bytes()==valid
    for bad in ['{', '{}', '{"next_id":true,"floor":0,"events":[]}', '{"next_id":2,"floor":2,"events":[]}', '{"next_id":2,"floor":0,"events":[{"id":2,"event":{"key":"x","delta":1}}]}']:
        p.write_text(bad)
        try:DiskJournal(p).read()
        except ValueError:pass
        else:raise AssertionError(bad)
        assert p.read_text()==bad

import os
from contextlib import ExitStack
from unittest.mock import patch
for method,arg in [('append',{'key':'new','delta':2}),('checkpoint',1)]:
    with tempfile.TemporaryDirectory() as temp:
        path=Path(temp)/'atomic.json';journal=DiskJournal(path)
        journal.append({'key':'old','delta':1});journal.append({'key':'other','delta':3})
        before=path.read_bytes();operations=(os.replace,os.rename)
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
        assert path.read_bytes()==before
        assert sorted(p.name for p in Path(temp).iterdir())==['atomic.json']
        if method=='append':
            assert journal.append(arg)==3;floor=0;ids=[1,2,3]
        else:
            journal.checkpoint(arg);assert [e['id'] for e in journal.read()]==[2]
            assert journal.append({'key':'new','delta':2})==3;floor=1;ids=[2,3]
        assert [e['id'] for e in DiskJournal(path).read()]==ids
        data=json.loads(path.read_text());assert (data['floor'],data['next_id'])==(floor,4)
        assert sorted(p.name for p in Path(temp).iterdir())==['atomic.json']
