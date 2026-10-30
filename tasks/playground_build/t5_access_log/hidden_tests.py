import json, subprocess, sys, tempfile
from pathlib import Path
ws=Path(sys.argv[1]); sys.path.insert(0,str(ws))
from accesslog.report import summarize
lines=['{"method":"GET","path":"/a","status":200,"duration_ms":0}','', '{"method":"POST","path":"/a","status":500,"duration_ms":0}', '{"method":"GET","path":"/a","status":404,"duration_ms":1}', '{"method":"GET","path":"/b","status":503,"duration_ms":5}']
assert summarize(lines)=={'requests':4,'errors':2,'paths':{'/a':{'count':3,'errors':1,'total_ms':1,'average_ms':0.33},'/b':{'count':1,'errors':1,'total_ms':5,'average_ms':5.0}}}
valid={'method':'GET','path':'/','status':200,'duration_ms':1}
bad_records=['not json']
for field,value in [('method',None),('method',3),('path',None),('path',[]),('status',True),('status',200.5),('duration_ms',True),('duration_ms',-1),('duration_ms',1.5)]:
 bad_records.append(json.dumps({**valid,field:value}))
for field in valid:
 bad_records.append(json.dumps({key:value for key,value in valid.items() if key!=field}))
for bad in bad_records:
 try: summarize([bad])
 except (ValueError,TypeError): pass
 else: raise AssertionError(bad)
with tempfile.TemporaryDirectory() as d:
 p=Path(d); inp=p/'in.ndjson'; out=p/'out.json'; inp.write_text('\n'.join(lines)); out.write_text('old')
 r=subprocess.run([sys.executable,'-m','accesslog.cli',str(inp),str(out)],cwd=ws,capture_output=True,text=True)
 assert r.returncode==0 and json.loads(out.read_text())==summarize(lines)
 before=out.read_bytes()
 for bad in bad_records:
  inp.write_text(bad)
  r=subprocess.run([sys.executable,'-m','accesslog.cli',str(inp),str(out)],cwd=ws,capture_output=True,text=True)
  assert r.returncode!=0 and r.stderr and out.read_bytes()==before
