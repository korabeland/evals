import json, subprocess, sys, tempfile
from pathlib import Path
ws=Path(sys.argv[1])
with tempfile.TemporaryDirectory() as d:
 db=Path(d)/'q.json'
 def run(*a): return subprocess.run([sys.executable,'-m','workqueue.cli',str(db),*a],cwd=ws,capture_output=True,text=True)
 def items(command='list'):
  result=run(command); assert result.returncode==0, result.stderr
  return json.loads(result.stdout)
 def rejected(*args):
  before=db.read_bytes(); result=run(*args)
  assert result.returncode!=0 and result.stderr and db.read_bytes()==before
 assert run('add','b','Second task').returncode==0
 assert run('add','a','First task').returncode==0
 expected=[{'id':'a','title':'First task','status':'todo'},{'id':'b','title':'Second task','status':'todo'}]
 assert items('ready')==expected
 rejected('finish','a')
 assert run('start','a').returncode==0
 assert items()==[{'id':'a','title':'First task','status':'doing'},expected[1]]
 assert items('ready')==[expected[1]]
 rejected('start','a')
 assert run('finish','a').returncode==0
 assert items()==[{'id':'a','title':'First task','status':'done'},expected[1]]
 assert items('ready')==[expected[1]]
 rejected('start','a'); rejected('finish','a')
 assert run('reopen','a').returncode==0
 assert items()==expected
 rejected('reopen','a')
 assert run('start','b').returncode==0
 rejected('reopen','b')
 assert items('ready')==[expected[0]]
 rejected('start','missing')
 rejected('finish','missing')
 rejected('reopen','missing')
 rejected('add','a','duplicate')
 rejected('add','c','')
 rejected('add','c','   ')
