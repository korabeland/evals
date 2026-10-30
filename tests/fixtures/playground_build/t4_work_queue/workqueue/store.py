import json, os, tempfile
from pathlib import Path
def load(path):
 p=Path(path); return json.loads(p.read_text()) if p.exists() else []
def save(path,items):
 p=Path(path); p.parent.mkdir(parents=True,exist_ok=True); fd,n=tempfile.mkstemp(dir=p.parent,text=True)
 try:
  with os.fdopen(fd,'w') as f: json.dump(items,f)
  os.replace(n,p)
 finally:
  if os.path.exists(n): os.unlink(n)
