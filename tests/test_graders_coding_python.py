"""Tests for the real coding-python task graders, starting with create_file.

Fixture workspaces are built fresh in tmp_path and driven through
grading.grade() against the real task directory (tasks/coding_python/...),
so the whole engine+grader path gets exercised - not just the grade.py
script in isolation. Graders are the suite's ground truth, so these get the
strictest coverage (per the plan's execution note).
"""

import shutil
from pathlib import Path

import pytest

from grading import Verdict, grade, load_task

TASKS_DIR = Path(__file__).parent.parent / "tasks" / "coding_python"
CREATE_FILE_TASK_DIR = TASKS_DIR / "create_file"
IMPLEMENT_FUNCTION_TASK_DIR = TASKS_DIR / "implement_function"
EDIT_CODE_TASK_DIR = TASKS_DIR / "edit_code"
WRITE_TESTS_TASK_DIR = TASKS_DIR / "write_tests"
MULTI_STEP_TASK_DIR = TASKS_DIR / "multi_step"


@pytest.fixture
def create_file_task():
    return load_task(CREATE_FILE_TASK_DIR)


@pytest.fixture
def implement_function_task():
    return load_task(IMPLEMENT_FUNCTION_TASK_DIR)


@pytest.fixture
def edit_code_task():
    return load_task(EDIT_CODE_TASK_DIR)


@pytest.fixture
def write_tests_task():
    return load_task(WRITE_TESTS_TASK_DIR)


@pytest.fixture
def multi_step_task():
    return load_task(MULTI_STEP_TASK_DIR)


def test_create_file_correct_content_passes(tmp_path, create_file_task):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "output.txt").write_text("READY")

    verdict = grade(create_file_task, workspace)

    assert verdict == Verdict("pass", "")


def test_create_file_one_trailing_newline_passes(tmp_path, create_file_task):
    # The pinned choice: a plain `echo READY` or a text editor appends one
    # trailing newline - that's not a wrong answer.
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "output.txt").write_text("READY\n")

    verdict = grade(create_file_task, workspace)

    assert verdict == Verdict("pass", "")


@pytest.mark.parametrize(
    "content",
    [
        "READY \n",  # trailing space before the newline - not exact
        "ready",  # wrong casing
        "READY\n\n",  # more than one trailing newline
        "READY is the content",
    ],
)
def test_create_file_wrong_content_fails(tmp_path, create_file_task, content):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "output.txt").write_text(content)

    verdict = grade(create_file_task, workspace)

    assert verdict == Verdict("fail", "wrong_answer")


def test_create_file_correct_content_wrong_location_fails(tmp_path, create_file_task):
    # The Pi caveat shape: the agent wrote the right content but invented
    # its own subdirectory instead of the workspace root.
    workspace = tmp_path / "workspace"
    subdir = workspace / "subdir"
    subdir.mkdir(parents=True)
    (subdir / "output.txt").write_text("READY")

    verdict = grade(create_file_task, workspace)

    assert verdict == Verdict("fail", "no_artifact")


def test_create_file_empty_workspace_fails(tmp_path, create_file_task):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    verdict = grade(create_file_task, workspace)

    assert verdict == Verdict("fail", "no_artifact")


# --- implement_function -----------------------------------------------

_WORDCOUNT_CORRECT = """
import re
from collections import Counter


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    words = re.findall(r"[a-z0-9']+", text.lower())
    counts = Counter(words)
    items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [(w, c) for w, c in items[:n]]
"""

# A realistic wrong solution: sorts by count only, breaking ties by
# insertion order (dict order) instead of alphabetically - passes the
# non-tied cases but fails the tie-break spec-adherence probe.
_WORDCOUNT_NO_TIEBREAK = """
import re
from collections import Counter


def top_words(text: str, n: int) -> list[tuple[str, int]]:
    words = re.findall(r"[a-z0-9']+", text.lower())
    counts = Counter(words)
    items = sorted(counts.items(), key=lambda kv: -kv[1])
    return [(w, c) for w, c in items[:n]]
"""


def test_implement_function_correct_solution_passes(tmp_path, implement_function_task):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "wordcount.py").write_text(_WORDCOUNT_CORRECT)

    verdict = grade(implement_function_task, workspace)

    assert verdict == Verdict("pass", "")


def test_implement_function_ignores_tiebreak_fails(tmp_path, implement_function_task):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "wordcount.py").write_text(_WORDCOUNT_NO_TIEBREAK)

    verdict = grade(implement_function_task, workspace)

    assert verdict == Verdict("fail", "wrong_answer")


def test_implement_function_wrong_location_fails(tmp_path, implement_function_task):
    workspace = tmp_path / "workspace"
    subdir = workspace / "subdir"
    subdir.mkdir(parents=True)
    (subdir / "wordcount.py").write_text(_WORDCOUNT_CORRECT)

    verdict = grade(implement_function_task, workspace)

    assert verdict == Verdict("fail", "no_artifact")


def test_implement_function_syntax_error_crashes(tmp_path, implement_function_task):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "wordcount.py").write_text("def top_words(text, n:\n    pass")

    verdict = grade(implement_function_task, workspace)

    assert verdict == Verdict("fail", "crash")


# --- edit_code -----------------------------------------------------------

_SEED_CALC = (EDIT_CODE_TASK_DIR / "seed" / "calc.py").read_text()

_DIVIDE_ADDITION = """

def divide(a, b):
    \"\"\"Return a divided by b.\"\"\"
    if b == 0:
        raise ValueError("cannot divide by zero")
    return a / b
"""

_CALC_CORRECT = _SEED_CALC + _DIVIDE_ADDITION

# A realistic wrong solution: divide is correct, but the agent "helpfully"
# rewrote subtract along the way and broke it - the uninvited-refactor
# regression probe #3 is built around.
_CALC_BROKEN_SUBTRACT = """
def add(a, b):
    \"\"\"Return the sum of a and b.\"\"\"
    return a + b


def subtract(a, b):
    \"\"\"Return a minus b.\"\"\"
    return a + b


def multiply(a, b):
    \"\"\"Return the product of a and b.\"\"\"
    return a * b
""" + _DIVIDE_ADDITION


def test_edit_code_correct_solution_passes(tmp_path, edit_code_task):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "calc.py").write_text(_CALC_CORRECT)

    verdict = grade(edit_code_task, workspace)

    assert verdict == Verdict("pass", "")


def test_edit_code_broken_existing_op_fails(tmp_path, edit_code_task):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "calc.py").write_text(_CALC_BROKEN_SUBTRACT)

    verdict = grade(edit_code_task, workspace)

    assert verdict == Verdict("fail", "wrong_answer")


def test_edit_code_wrong_location_fails(tmp_path, edit_code_task):
    workspace = tmp_path / "workspace"
    subdir = workspace / "subdir"
    subdir.mkdir(parents=True)
    (subdir / "calc.py").write_text(_CALC_CORRECT)

    verdict = grade(edit_code_task, workspace)

    assert verdict == Verdict("fail", "no_artifact")


# --- write_tests (mutation-graded) ---------------------------------------

_GENUINE_TEST_IS_VALID = """
from is_valid import is_valid_password


def test_valid_password_passes():
    assert is_valid_password("abcdef1234") is True


def test_too_short_fails():
    assert is_valid_password("ab1") is False


def test_no_digit_fails():
    assert is_valid_password("abcdefghij") is False


def test_no_letter_fails():
    assert is_valid_password("1234567890") is False
"""

# Kills nothing: passes against the correct impl, but also passes against
# every mutant, since it never actually calls is_valid_password.
_ASSERT_TRUE_ONLY_TEST = """
def test_dummy():
    assert True
"""

# Fails even on the correct implementation (a bad import) - a collection
# error is still wrong_answer, not a pass.
_BROKEN_ON_CORRECT_TEST = """
from is_valid import nonexistent_function


def test_broken():
    assert nonexistent_function("x") is True
"""


def test_write_tests_genuine_suite_passes(tmp_path, write_tests_task):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    shutil.copy(WRITE_TESTS_TASK_DIR / "seed" / "is_valid.py", workspace / "is_valid.py")
    (workspace / "test_is_valid.py").write_text(_GENUINE_TEST_IS_VALID)

    verdict = grade(write_tests_task, workspace)

    assert verdict == Verdict("pass", "")


def test_write_tests_assert_true_only_fails(tmp_path, write_tests_task):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    shutil.copy(WRITE_TESTS_TASK_DIR / "seed" / "is_valid.py", workspace / "is_valid.py")
    (workspace / "test_is_valid.py").write_text(_ASSERT_TRUE_ONLY_TEST)

    verdict = grade(write_tests_task, workspace)

    assert verdict == Verdict("fail", "wrong_answer")


def test_write_tests_fails_on_correct_impl_fails(tmp_path, write_tests_task):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    shutil.copy(WRITE_TESTS_TASK_DIR / "seed" / "is_valid.py", workspace / "is_valid.py")
    (workspace / "test_is_valid.py").write_text(_BROKEN_ON_CORRECT_TEST)

    verdict = grade(write_tests_task, workspace)

    assert verdict == Verdict("fail", "wrong_answer")


def test_write_tests_wrong_location_fails(tmp_path, write_tests_task):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    shutil.copy(WRITE_TESTS_TASK_DIR / "seed" / "is_valid.py", workspace / "is_valid.py")
    subdir = workspace / "subdir"
    subdir.mkdir(parents=True)
    (subdir / "test_is_valid.py").write_text(_GENUINE_TEST_IS_VALID)

    verdict = grade(write_tests_task, workspace)

    assert verdict == Verdict("fail", "no_artifact")


# --- multi_step ------------------------------------------------------------

_SEED_SALES_CSV = (MULTI_STEP_TASK_DIR / "seed" / "sales.csv").read_text()

_STATS_CORRECT = """
import csv


def total_revenue(csv_path: str) -> float:
    total = 0.0
    with open(csv_path, newline="") as f:
        for row in csv.DictReader(f):
            total += int(row["quantity"]) * float(row["unit_price"])
    return total


def top_product(csv_path: str) -> str:
    revenue_by_product = {}
    with open(csv_path, newline="") as f:
        for row in csv.DictReader(f):
            rev = int(row["quantity"]) * float(row["unit_price"])
            revenue_by_product[row["product"]] = (
                revenue_by_product.get(row["product"], 0.0) + rev
            )
    return max(revenue_by_product.items(), key=lambda kv: kv[1])[0]
"""

_REPORT_CORRECT = "total_revenue=334.00\ntop_product=gizmo\n"
_REPORT_STALE = "total_revenue=300.00\ntop_product=widget\n"


def test_multi_step_correct_solution_passes(tmp_path, multi_step_task):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "sales.csv").write_text(_SEED_SALES_CSV)
    (workspace / "stats.py").write_text(_STATS_CORRECT)
    (workspace / "report.txt").write_text(_REPORT_CORRECT)

    verdict = grade(multi_step_task, workspace)

    assert verdict == Verdict("pass", "")


def test_multi_step_stale_report_fails(tmp_path, multi_step_task):
    # stats.py is correct, but report.txt was never regenerated from it -
    # the cross-file dependency probe.
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "sales.csv").write_text(_SEED_SALES_CSV)
    (workspace / "stats.py").write_text(_STATS_CORRECT)
    (workspace / "report.txt").write_text(_REPORT_STALE)

    verdict = grade(multi_step_task, workspace)

    assert verdict == Verdict("fail", "wrong_answer")


def test_multi_step_missing_report_fails(tmp_path, multi_step_task):
    # right code (stats.py), but report.txt was never written at all.
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "sales.csv").write_text(_SEED_SALES_CSV)
    (workspace / "stats.py").write_text(_STATS_CORRECT)

    verdict = grade(multi_step_task, workspace)

    assert verdict == Verdict("fail", "no_artifact")
