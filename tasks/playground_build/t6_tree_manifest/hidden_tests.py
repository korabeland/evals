import hashlib, json, os, subprocess, sys, tempfile
from pathlib import Path
ws=Path(sys.argv[1]); sys.path.insert(0,str(ws))
from treemanifest.manifest import build
from treemanifest.verify import verify
with tempfile.TemporaryDirectory() as d:
 root=Path(d)/'tree'; root.mkdir(); (root/'z.txt').write_bytes(b'zulu'); (root/'a.txt').write_bytes(b'alpha'); (root/'sub').mkdir(); (root/'sub'/'c').write_bytes(b'gamma'); (root/'sub'/'b').write_bytes(b'beta')
 link=root/'shortcut'
 try: link.symlink_to(root/'a.txt')
 except (OSError, NotImplementedError): link=None
 m=build(root)
 assert set(m)=={'z.txt','a.txt','sub/c','sub/b'}
 assert m=={'z.txt':{'size':4,'sha256':hashlib.sha256(b'zulu').hexdigest()},'a.txt':{'size':5,'sha256':hashlib.sha256(b'alpha').hexdigest()},'sub/c':{'size':5,'sha256':hashlib.sha256(b'gamma').hexdigest()},'sub/b':{'size':4,'sha256':hashlib.sha256(b'beta').hexdigest()}}
 assert verify(root,m)=={'missing':[],'changed':[],'extra':[]}
 manifest=Path(d)/'manifest.json'
 create=subprocess.run([sys.executable,'-m','treemanifest.cli','create',str(root),str(manifest)],cwd=ws,capture_output=True,text=True)
 assert create.returncode==0, create.stderr
 assert json.loads(manifest.read_text())==m
 check=subprocess.run([sys.executable,'-m','treemanifest.cli','check',str(root),str(manifest)],cwd=ws,capture_output=True,text=True)
 assert check.returncode==0, check.stderr
 if link: assert 'shortcut' not in json.loads(manifest.read_text())
 (root/'z.txt').write_text('other-z'); (root/'a.txt').write_text('other-a'); (root/'new-z').write_text('new-z'); (root/'new-a').write_text('new-a'); (root/'sub'/'c').unlink(); (root/'sub'/'b').unlink()
 differences={'missing':['sub/b','sub/c'],'changed':['a.txt','z.txt'],'extra':['new-a','new-z']}
 assert verify(root,m)==differences
 manifest.write_text(json.dumps(m))
 check=subprocess.run([sys.executable,'-m','treemanifest.cli','check',str(root),str(manifest)],cwd=ws,capture_output=True,text=True)
 assert check.returncode==1 and json.loads(check.stdout)==differences
 for invalid in [[],{'../escape':{'size':0,'sha256':'0'*64}},{'a':{'size':True,'sha256':'0'*64}},{'a':{'size':1,'sha256':'0'*63}}]:
  manifest.write_text(json.dumps(invalid))
  check=subprocess.run([sys.executable,'-m','treemanifest.cli','check',str(root),str(manifest)],cwd=ws,capture_output=True,text=True)
  assert check.returncode==2
