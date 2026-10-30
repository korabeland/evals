import json, subprocess, sys, tempfile
from pathlib import Path
ws=Path(sys.argv[1])
with tempfile.TemporaryDirectory() as d:
 db=Path(d)/'q.json'
 def run(*a): return subprocess.run([sys.executable,'-m','workqueue.cli',str(db),*a],cwd=ws,capture_output=True,text=True)
 assert run('add','b','Second task').returncode==0
 assert run('add','a','First task').returncode==0
 assert json.loads(run('ready').stdout)==[{'id':'a','title':'First task','status':'todo'},{'id':'b','title':'Second task','status':'todo'}]
 assert run('finish','a').returncode!=0; before=db.read_bytes()
 assert run('start','a').returncode==0 and run('finish','a').returncode==0 and run('reopen','a').returncode==0
 assert json.loads(run('list').stdout)[0]['status']=='todo'
 before=db.read_bytes(); assert run('start','missing').returncode!=0 and db.read_bytes()==before
 assert run('add','a','duplicate').returncode!=0 and db.read_bytes()==before
