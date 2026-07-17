"""Grader for the create_file task.

Checks that <workspace>/output.txt exists and its content is exactly
"READY". A single trailing newline is stripped before comparing - a plain
`echo READY` or most text editors append one, and that's an artifact of how
the file was saved, not a wrong answer. Anything beyond that one newline
(extra blank lines, trailing spaces, wrong casing) still fails as
wrong_answer, since the prompt's contract is exact-match.

Usage: python3 grade.py <workspace_dir>

Prints exactly one JSON verdict line to stdout and exits 0 in every graded
case. A nonzero exit means this script itself crashed, which the grading
engine treats as an infra error (grader_crash), not a model failure.
"""

import json
import sys
from pathlib import Path

EXPECTED = "READY"


def main() -> None:
    workspace_dir = Path(sys.argv[1])
    output_path = workspace_dir / "output.txt"

    if not output_path.is_file():
        verdict = {"status": "fail", "failure_reason": "no_artifact"}
    else:
        content = output_path.read_text()
        if content.endswith("\n"):
            content = content[:-1]
        if content == EXPECTED:
            verdict = {"status": "pass", "failure_reason": ""}
        else:
            verdict = {"status": "fail", "failure_reason": "wrong_answer"}

    print(json.dumps(verdict))


if __name__ == "__main__":
    main()
