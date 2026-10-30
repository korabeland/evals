import argparse,json,sys
from pathlib import Path
from .manifest import build
from .verify import verify
def main():
 p=argparse.ArgumentParser(); sub=p.add_subparsers(dest='cmd',required=True)
 for cmd in ('create','check'):
  s=sub.add_parser(cmd); s.add_argument('root'); s.add_argument('manifest')
 a=p.parse_args()
 try:
  if a.cmd=='create': Path(a.manifest).write_text(json.dumps(build(a.root),sort_keys=True,indent=2)+'\n'); return 0
  result=verify(a.root,json.loads(Path(a.manifest).read_text())); print(json.dumps(result,sort_keys=True)); return 0 if not any(result.values()) else 1
 except Exception as e: print(f'error: {e}',file=sys.stderr); return 2
if __name__=='__main__': raise SystemExit(main())
