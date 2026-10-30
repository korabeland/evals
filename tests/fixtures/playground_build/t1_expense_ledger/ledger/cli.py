import argparse, json, sys
from .service import Ledger

def main():
    p=argparse.ArgumentParser(); p.add_argument('path'); p.add_argument('command',choices=['add','list','summary']); p.add_argument('values',nargs='*'); a=p.parse_args(); ledger=Ledger(a.path)
    try:
        if a.command=='add':
            if len(a.values)!=4: raise ValueError('add requires DATE CATEGORY AMOUNT NOTE')
            ledger.add(*a.values)
        elif a.command=='list': print(json.dumps(ledger.list()))
        else: print(json.dumps(ledger.summary()))
    except Exception as e: print(f'error: {e}',file=sys.stderr); return 2
    return 0
if __name__=='__main__': raise SystemExit(main())
