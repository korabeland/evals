import hashlib, json, os, subprocess, sys, tempfile
from pathlib import Path
ws=Path(sys.argv[1]); sys.path.insert(0,str(ws))
from treemanifest.manifest import build
from treemanifest.verify import verify
with tempfile.TemporaryDirectory() as d:
 root=Path(d)/'tree'; root.mkdir(); (root/'a.txt').write_bytes(b'alpha'); (root/'sub').mkdir(); (root/'sub'/'b').write_bytes(b'beta')
 link=root/'shortcut'
 try: link.symlink_to(root/'a.txt')
 except (OSError, NotImplementedError): link=None
 m=build(root)
 assert set(m)=={'a.txt','sub/b'}
 assert m=={'a.txt':{'size':5,'sha256':hashlib.sha256(b'alpha').hexdigest()},'sub/b':{'size':4,'sha256':hashlib.sha256(b'beta').hexdigest()}}
 assert verify(root,m)=={'missing':[],'changed':[],'extra':[]}
 manifest=Path(d)/'manifest.json'
 create=subprocess.run([sys.executable,'-m','treemanifest.cli','create',str(root),str(manifest)],cwd=ws,capture_output=True,text=True)
 assert create.returncode==0, create.stderr
 assert json.loads(manifest.read_text())==m
 check=subprocess.run([sys.executable,'-m','treemanifest.cli','check',str(root),str(manifest)],cwd=ws,capture_output=True,text=True)
 assert check.returncode==0, check.stderr
 if link: assert 'shortcut' not in json.loads(manifest.read_text())
 (root/'a.txt').write_text('other'); (root/'new').write_text('new'); (root/'sub'/'b').unlink()
 differences={'missing':['sub/b'],'changed':['a.txt'],'extra':['new']}
 assert verify(root,m)==differences
 manifest.write_text(json.dumps(m))
 check=subprocess.run([sys.executable,'-m','treemanifest.cli','check',str(root),str(manifest)],cwd=ws,capture_output=True,text=True)
 assert check.returncode==1 and json.loads(check.stdout)==differences
 for invalid in [[],{'../escape':{'size':0,'sha256':'0'*64}},{'a':{'size':True,'sha256':'0'*64}},{'a':{'size':1,'sha256':'0'*63}}]:
  manifest.write_text(json.dumps(invalid))
  check=subprocess.run([sys.executable,'-m','treemanifest.cli','check',str(root),str(manifest)],cwd=ws,capture_output=True,text=True)
  assert check.returncode==2 and check.stderr
