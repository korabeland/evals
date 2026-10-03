"""Short T0 harness screen. Results are separate from historical results.csv."""
import argparse
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import runner
import ollamaapi
import resultslog


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--harness',action='append',choices=['pi','opencode','mini-swe-agent'])
    parser.add_argument('--full-t0',action='store_true',help='Run all five smoke tasks instead of create_file only.')
    parser.add_argument('--reps',type=int,default=1)
    args=parser.parse_args()
    ps=ollamaapi.fetch_json(runner.PROXY_UPSTREAM+'/api/ps')
    if not any(ollamaapi.tag_matches(m['name'],'qwen3.6-35b-a3b',exact=True) for m in ps.get('models',[])):
        print('skip: daily driver is not already resident; this screen will not load a model')
        return 0
    path=Path('artifacts/smoke-results.csv');path.parent.mkdir(exist_ok=True)
    rc=runner.run(['qwen3.6-35b-a3b'],args.harness or ['pi','opencode','mini-swe-agent'],
                  'coding-python',task=None if args.full_t0 else 'create_file',reps=args.reps,results_path=path,agent_cap_s=90)
    rows=resultslog.read(path)
    return rc or int(any(r['status']!='pass' for r in rows[-(len(args.harness or [1,2,3])*args.reps*(5 if args.full_t0 else 1)):]))

if __name__=='__main__':sys.exit(main())
