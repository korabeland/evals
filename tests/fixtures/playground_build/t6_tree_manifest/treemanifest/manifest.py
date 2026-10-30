import hashlib, os
from pathlib import Path
def build(root):
 root=Path(root); result={}
 for current,dirs,files in os.walk(root,followlinks=False):
  dirs[:]=[d for d in dirs if not (Path(current)/d).is_symlink()]
  for name in files:
   p=Path(current)/name
   if p.is_symlink() or not p.is_file(): continue
   data=p.read_bytes(); result[p.relative_to(root).as_posix()]={'size':len(data),'sha256':hashlib.sha256(data).hexdigest()}
 return dict(sorted(result.items()))
