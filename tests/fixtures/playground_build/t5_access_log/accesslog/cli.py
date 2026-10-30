import argparse,json,os,sys,tempfile
from pathlib import Path
from .report import summarize
def main():
 p=argparse.ArgumentParser(); p.add_argument('input'); p.add_argument('output'); a=p.parse_args()
 try:
  with open(a.input,encoding='utf8') as f: report=summarize(f)
  out=Path(a.output); fd,n=tempfile.mkstemp(dir=out.parent or Path('.'),text=True)
  try:
   with os.fdopen(fd,'w') as f: json.dump(report,f,indent=2,sort_keys=True); f.write('\n')
   os.replace(n,out)
  finally:
   if os.path.exists(n): os.unlink(n)
 except Exception as e: print(f'error: {e}',file=sys.stderr); return 1
 return 0
if __name__=='__main__': raise SystemExit(main())
