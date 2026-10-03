"""Hidden behavioral checks, executed outside the agent workspace."""
import json
import subprocess
import sys
from pathlib import Path

ws = Path(sys.argv[1]).resolve()
artifacts = ['app/offering.py', 'app/product.py', 'app/catalog.py', 'app/codec.py', 'app/pricing.py', 'app/cli.py']
if any(not (ws / name).is_file() for name in artifacts):
    print(json.dumps({"status": "fail", "failure_reason": "no_artifact"}))
else:
    result = subprocess.run([sys.executable, str(Path(__file__).parent / "hidden_tests.py"), str(ws)], cwd=ws, capture_output=True, text=True)
    (ws / "hidden_tests.log").write_text(result.stdout + result.stderr)
    print(json.dumps({"status": "pass" if result.returncode == 0 else "fail", "failure_reason": "" if result.returncode == 0 else "wrong_answer"}))
