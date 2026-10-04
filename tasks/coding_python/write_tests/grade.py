"""Mutation grader: tests must pass the corrected ASCII-only seed and fail
six mutants: missing rules, length boundaries and Unicode letters.
Every round writes a diagnostic log beside the submitted test file.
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
    TASK_DIR / "mutants" / "mutant_short_boundary.py",
    TASK_DIR / "mutants" / "mutant_long_boundary.py",
    TASK_DIR / "mutants" / "mutant_unicode_letter.py",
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
        log_dir = test_file.parent / "mutation_logs"
        log_dir.mkdir(exist_ok=True)
        (log_dir / (impl_file.stem + ".txt")).write_text(result.stdout + result.stderr)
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

    # Only pytest's test-failure exit kills a mutant; collection errors do not prove coverage.
    for mutant in MUTANTS:
        mutant_exit = _run_pytest(test_file, mutant)
        if mutant_exit != 1:
            print(json.dumps(_verdict("fail", "wrong_answer")))
            return

    print(json.dumps(_verdict("pass")))


if __name__ == "__main__":
    main()
