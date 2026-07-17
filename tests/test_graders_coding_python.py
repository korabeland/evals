"""Tests for the real coding-python task graders, starting with create_file.

Fixture workspaces are built fresh in tmp_path and driven through
grading.grade() against the real task directory (tasks/coding_python/...),
so the whole engine+grader path gets exercised - not just the grade.py
script in isolation. Graders are the suite's ground truth, so these get the
strictest coverage (per the plan's execution note).
"""

from pathlib import Path

import pytest

from grading import Verdict, grade, load_task

TASKS_DIR = Path(__file__).parent.parent / "tasks" / "coding_python"
CREATE_FILE_TASK_DIR = TASKS_DIR / "create_file"


@pytest.fixture
def create_file_task():
    return load_task(CREATE_FILE_TASK_DIR)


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
