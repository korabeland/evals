import argparse,sys
from .merge import merge_files
def main():
 p=argparse.ArgumentParser(); p.add_argument('left'); p.add_argument('right'); p.add_argument('output'); a=p.parse_args()
 try: merge_files(a.left,a.right,a.output)
 except Exception as e: print(f'error: {e}',file=sys.stderr); return 1
 return 0
if __name__=='__main__': raise SystemExit(main())
