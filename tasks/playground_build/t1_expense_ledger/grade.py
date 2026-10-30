import json
import subprocess
import sys
from pathlib import Path

ws = Path(sys.argv[1]).resolve()
files = ["ledger/model.py", "ledger/storage.py", "ledger/service.py", "ledger/cli.py"]
if any(not (ws / name).is_file() for name in files):
    print(json.dumps({"status": "fail", "failure_reason": "no_artifact"}))
else:
    result = subprocess.run([sys.executable, str(Path(__file__).with_name("hidden_tests.py")), str(ws)], cwd=ws, capture_output=True, text=True, timeout=30)
    ok = result.returncode == 0
    (ws / "grader_stdout.txt").write_text(result.stdout + result.stderr)
    print(json.dumps({"status": "pass" if ok else "fail", "failure_reason": "" if ok else "wrong_answer"}))
