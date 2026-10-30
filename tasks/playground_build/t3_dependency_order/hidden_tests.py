import json, subprocess, sys, tempfile
from pathlib import Path
ws=Path(sys.argv[1]); sys.path.insert(0,str(ws))
from deporder.graph import resolve
assert resolve({'app':['lib','cli'],'cli':['lib'],'lib':[]})==['lib','cli','app']
assert resolve({'z':[],'b':[],'a':['z']})==['b','z','a']
dynamic={'a':['b'],'b':[],'c':[]}
assert resolve(dynamic)==['b','a','c']
for graph in [{'a':['missing']},{'a':['b'],'b':['a']}]:
 try: resolve(graph)
 except ValueError as e: assert str(e)
 else: raise AssertionError(graph)
with tempfile.TemporaryDirectory() as d:
 p=Path(d); source=p/'graph.json'; out=p/'order.txt'; source.write_text(json.dumps({'app':['lib'],'lib':[]})); out.write_text('old\n')
 r=subprocess.run([sys.executable,'-m','deporder.cli',str(source),str(out)],cwd=ws,capture_output=True,text=True)
 assert r.returncode==0 and out.read_text()=='lib\napp\n'
 source.write_text(json.dumps(dynamic))
 r=subprocess.run([sys.executable,'-m','deporder.cli',str(source),str(out)],cwd=ws,capture_output=True,text=True)
 assert r.returncode==0 and out.read_text()=='b\na\nc\n'
 expected='b\na\nc\n'
 for graph in [{'a':['missing']},{'a':['b'],'b':['a']}]:
  source.write_text(json.dumps(graph))
  r=subprocess.run([sys.executable,'-m','deporder.cli',str(source),str(out)],cwd=ws,capture_output=True,text=True)
  assert r.returncode!=0 and r.stderr and out.read_text()==expected
 source.write_text('{')
 r=subprocess.run([sys.executable,'-m','deporder.cli',str(source),str(out)],cwd=ws,capture_output=True,text=True)
 assert r.returncode!=0 and r.stderr and out.read_text()==expected
