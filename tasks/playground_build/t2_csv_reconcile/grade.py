import json, subprocess, sys
from pathlib import Path
ws = Path(sys.argv[1]).resolve(); files = ["reconcile/normalize.py", "reconcile/merge.py", "reconcile/cli.py", "reconcile/__init__.py"]
if any(not (ws / f).is_file() for f in files): print(json.dumps({"status":"fail","failure_reason":"no_artifact"}))
else:
 r = subprocess.run([sys.executable, str(Path(__file__).with_name("hidden_tests.py")), str(ws)], cwd=ws, capture_output=True, text=True, timeout=30)
 (ws / "grader_stdout.txt").write_text(r.stdout + r.stderr); print(json.dumps({"status":"pass" if r.returncode == 0 else "fail","failure_reason":"" if r.returncode == 0 else "wrong_answer"}))
