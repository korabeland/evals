import json
import subprocess
import sys
from pathlib import Path

ws = Path(sys.argv[1]).resolve()
files = [
    "treemanifest/manifest.py",
    "treemanifest/verify.py",
    "treemanifest/cli.py",
    "treemanifest/__init__.py",
]
if any(not (ws / name).is_file() for name in files):
    print(json.dumps({"status": "fail", "failure_reason": "no_artifact"}))
else:
    completion = "__eval_hidden_checks_completed__"
    bootstrap = f"import runpy,sys; sys.argv=sys.argv[1:]; runpy.run_path(sys.argv[0],run_name='__main__'); print({completion!r})"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            bootstrap,
            str(Path(__file__).with_name("hidden_tests.py")),
            str(ws),
        ],
        cwd=ws,
        capture_output=True,
        text=True,
    )
    completed = result.returncode == 0 and result.stdout.splitlines()[-1:] == [
        completion
    ]
    (ws / "hidden_tests.log").write_text(result.stdout + result.stderr)
    print(
        json.dumps(
            {
                "status": "pass" if completed else "fail",
                "failure_reason": "" if completed else "wrong_answer",
            }
        )
    )
