import json, subprocess, sys, tempfile
from pathlib import Path
ws=Path(sys.argv[1]); sys.path.insert(0,str(ws))
from accesslog.report import summarize
lines=['{"method":"GET","path":"/a","status":200,"duration_ms":10}','', '{"method":"POST","path":"/a","status":503,"duration_ms":15}', '{"method":"GET","path":"/b","status":404,"duration_ms":5}']
assert summarize(lines)=={'requests':3,'errors':1,'paths':{'/a':{'count':2,'errors':1,'total_ms':25,'average_ms':12.5},'/b':{'count':1,'errors':0,'total_ms':5,'average_ms':5.0}}}
for bad in ['not json','{"method":"GET","path":"/","status":true,"duration_ms":1}']:
 try: summarize([bad])
 except (ValueError,TypeError): pass
 else: raise AssertionError(bad)
with tempfile.TemporaryDirectory() as d:
 p=Path(d); inp=p/'in.ndjson'; out=p/'out.json'; inp.write_text('\n'.join(lines)); out.write_text('old')
 r=subprocess.run([sys.executable,'-m','accesslog.cli',str(inp),str(out)],cwd=ws,capture_output=True,text=True)
 assert r.returncode==0 and json.loads(out.read_text())==summarize(lines)
 before=out.read_bytes(); inp.write_text('bad')
 r=subprocess.run([sys.executable,'-m','accesslog.cli',str(inp),str(out)],cwd=ws,capture_output=True,text=True)
 assert r.returncode!=0 and r.stderr and out.read_bytes()==before
