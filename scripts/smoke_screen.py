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
    parser.add_argument('--reps',type=int,default=1)
    args=parser.parse_args()
    if args.reps<1:parser.error('--reps must be positive')
    ps=ollamaapi.fetch_json(runner.PROXY_UPSTREAM+'/api/ps')
    if not any(ollamaapi.tag_matches(m['name'],'qwen3.6-35b-a3b',exact=True) for m in ps.get('models',[])):
        print('skip: daily driver is not already resident; this screen will not load a model')
        return 0
    path=Path('artifacts/smoke-results.csv');path.parent.mkdir(exist_ok=True)
    previous_count=len(resultslog.read(path))
    harnesses=args.harness or ['pi','opencode','mini-swe-agent']
    rc=runner.run(['qwen3.6-35b-a3b'],harnesses,
                  'coding-python',task=None,reps=args.reps,results_path=path,agent_cap_s=90)
    rows=resultslog.read(path)[previous_count:]
    return rc or int(len(rows)!=len(harnesses)*args.reps*5 or any(r['status']!='pass' for r in rows))

if __name__=='__main__':sys.exit(main())
