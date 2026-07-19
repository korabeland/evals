"""Grader for the write_tests task (mutation-graded).

The model wrote <workspace>/test_is_valid.py against the seeded, correct
is_valid.py. This grader never reads the test file's source - it proves the
tests actually pin the three validation rules by running pytest four times,
swapping the implementation the tests import each time:

  1. the real, correct is_valid.py -> pytest must PASS (else wrong_answer:
     the tests don't even hold up against a correct implementation).
  2. each of three mutants (mutants/mutant_no_*.py), one at a time, standing
     in as is_valid.py -> pytest must FAIL each time. A mutant that survives
     (pytest still passes) means the tests never pin the rule that mutant
     dropped -> wrong_answer. This is what kills `assert True`-style files:
     they pass round 1 but kill nothing.

Each round copies test_is_valid.py plus the round's is_valid.py into a
fresh temp dir and runs `python3 -m pytest test_is_valid.py -q` there, so
rounds never interfere with each other's imports.

Usage: python3 grade.py <workspace_dir>

Prints exactly one JSON verdict line to stdout and exits 0 in every graded
case. A nonzero exit means this script itself crashed, which the grading
engine treats as an infra error (grader_crash), not a model failure.
"""

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TASK_DIR = Path(__file__).parent
SEED_IMPL = TASK_DIR / "seed" / "is_valid.py"
MUTANTS = [
    TASK_DIR / "mutants" / "mutant_no_length.py",
    TASK_DIR / "mutants" / "mutant_no_digit.py",
    TASK_DIR / "mutants" / "mutant_no_letter.py",
]


def _verdict(status: str, failure_reason: str = "") -> dict:
    return {"status": status, "failure_reason": failure_reason}


def _pytest_available() -> bool:
    """This grader's whole mechanism is running pytest; if pytest isn't
    importable in this interpreter, every round would "fail" for infra
    reasons and misgrade the model. Preflight it instead."""
    return importlib.util.find_spec("pytest") is not None


def _run_pytest(test_file: Path, impl_file: Path) -> int:
    """Copy test_file + impl_file (as is_valid.py) into a fresh temp dir,
    run pytest there, and return its exit code."""
    with tempfile.TemporaryDirectory() as round_dir:
        round_dir = Path(round_dir)
        shutil.copy(test_file, round_dir / "test_is_valid.py")
        shutil.copy(impl_file, round_dir / "is_valid.py")
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "test_is_valid.py", "-q"],
            cwd=round_dir,
            capture_output=True,
            text=True,
        )
        return result.returncode


def main() -> None:
    if not _pytest_available():
        print(json.dumps(_verdict("error", "pytest_missing")))
        return

    workspace_dir = Path(sys.argv[1])
    test_file = workspace_dir / "test_is_valid.py"

    if not test_file.is_file():
        print(json.dumps(_verdict("fail", "no_artifact")))
        return

    # Round 1: the real implementation - the tests must pass against it.
    correct_exit = _run_pytest(test_file, SEED_IMPL)
    if correct_exit != 0:
        print(json.dumps(_verdict("fail", "wrong_answer")))
        return

    # Rounds 2-4: each mutant must be killed (pytest must fail).
    for mutant in MUTANTS:
        mutant_exit = _run_pytest(test_file, mutant)
        if mutant_exit == 0:
            print(json.dumps(_verdict("fail", "wrong_answer")))
            return

    print(json.dumps(_verdict("pass")))


if __name__ == "__main__":
    main()
