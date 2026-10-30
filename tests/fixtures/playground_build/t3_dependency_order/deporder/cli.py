import argparse, os, sys, tempfile
from pathlib import Path
from .lockfile import ordered
def main():
 p=argparse.ArgumentParser(); p.add_argument('input'); p.add_argument('output'); a=p.parse_args()
 try:
  lines=ordered(a.input); out=Path(a.output); fd,name=tempfile.mkstemp(dir=out.parent or Path('.'),text=True)
  try:
   with os.fdopen(fd,'w') as f: f.write(''.join(x+'\n' for x in lines))
   os.replace(name,out)
  finally:
   if os.path.exists(name): os.unlink(name)
 except Exception as e: print(f'error: {e}',file=sys.stderr); return 1
 return 0
if __name__=='__main__': raise SystemExit(main())
