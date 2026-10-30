import argparse,json,sys
from .service import Queue
def main():
 p=argparse.ArgumentParser(); p.add_argument('db'); p.add_argument('command',choices=['add','start','finish','reopen','list','ready']); p.add_argument('args',nargs='*'); a=p.parse_args(); q=Queue(a.db)
 try:
  if a.command=='add':
   if len(a.args)!=2: raise ValueError('add requires ID TITLE')
   q.add(*a.args)
  elif a.command in ('list','ready'): print(json.dumps(getattr(q,a.command)()))
  else:
   if len(a.args)!=1: raise ValueError('command requires ID')
   q.transition(a.args[0],a.command)
 except Exception as e: print(f'error: {e}',file=sys.stderr); return 1
 return 0
if __name__=='__main__': raise SystemExit(main())
