import json, os, tempfile
from pathlib import Path

def load(path):
    p=Path(path)
    return json.loads(p.read_text()) if p.exists() else []

def save(path, rows):
    p=Path(path); p.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(dir=p.parent,text=True)
    try:
        with os.fdopen(fd,'w') as f: json.dump(rows,f,ensure_ascii=False)
        os.replace(name,p)
    finally:
        if os.path.exists(name): os.unlink(name)
