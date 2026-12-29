"""Short T0 harness screen. Rows go to artifacts/smoke-results.csv, apart from your results."""
import argparse
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import config
import runner
import jobnames
import ollamaapi
import resultslog
import settings
import setup_check


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model',default=setup_check.DEFAULT_MODEL,metavar='NAME',
                        help='Model name from models.toml or your settings file (default: %(default)s).')
    parser.add_argument('--harness',action='append',choices=['pi','opencode','mini-swe-agent'])
    parser.add_argument('--reps',type=int,default=1)
    args=parser.parse_args()
    if args.reps<1:parser.error('--reps must be positive')
    try:
        models=config.load_effective_models(runner.MODELS_TOML,settings.load_settings().models)
    except config.ConfigError as error:
        parser.error(str(error))
    if args.model not in models:parser.error(f'unknown model: {args.model}')
    with jobnames.running('coding-python'):
        ps=ollamaapi.fetch_json(runner.PROXY_UPSTREAM+'/api/ps')
    if not any(ollamaapi.tag_matches(m['name'],models[args.model].tag,exact=True) for m in ps.get('models',[])):
        print(f'skip: {args.model} is not already loaded; this screen will not load a model')
        return 0
    path=Path('artifacts/smoke-results.csv');path.parent.mkdir(exist_ok=True)
    previous_count=len(resultslog.read(path))
    harnesses=args.harness or ['pi','opencode','mini-swe-agent']
    rc=runner.run([args.model],harnesses,
                  'coding-python',task=None,reps=args.reps,results_path=path,agent_cap_s=90)
    rows=resultslog.read(path)[previous_count:]
    return rc or int(len(rows)!=len(harnesses)*args.reps*5 or any(r['status']!='pass' for r in rows))

if __name__=='__main__':sys.exit(main())
