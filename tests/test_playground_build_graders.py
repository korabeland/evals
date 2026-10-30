"""Reference and failure checks for the hidden playground-build graders."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import config
import pytest

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / "tasks" / "playground_build"
FIXTURES = ROOT / "tests" / "fixtures" / "playground_build"


def _grade(task, workspace):
    result = subprocess.run(
        [sys.executable, str(PACK / task / "grade.py"), str(workspace)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_pack_is_discovered_with_six_tasks():
    pack = config.discover_packs(ROOT / "tasks")["playground-build"]
    task_ids = [task.id for task in __import__("runner")._load_pack_tasks(pack, None)]
    assert task_ids == [
        "t1_expense_ledger",
        "t2_csv_reconcile",
        "t3_dependency_order",
        "t4_work_queue",
        "t5_access_log",
        "t6_tree_manifest",
    ]


def test_each_grader_accepts_reference_and_rejects_empty_or_partial_workspace(tmp_path):
    for task_dir in sorted(PACK.iterdir()):
        if not task_dir.is_dir():
            continue
        reference = tmp_path / f"{task_dir.name}-reference"
        shutil.copytree(FIXTURES / task_dir.name, reference)
        assert _grade(task_dir.name, reference)["status"] == "pass"

        empty = tmp_path / f"{task_dir.name}-empty"
        empty.mkdir()
        assert _grade(task_dir.name, empty)["failure_reason"] == "no_artifact"

        partial = tmp_path / f"{task_dir.name}-partial"
        partial.mkdir()
        # One plausible source file must not satisfy the behavioral grader.
        import tomllib

        artifacts = tomllib.loads((task_dir / "task.toml").read_text())["artifacts"]
        source = reference / artifacts[0]
        target = partial / artifacts[0]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        assert _grade(task_dir.name, partial)["status"] == "fail"


@pytest.mark.parametrize(
    ("task", "module"),
    [
        ("t3_dependency_order", "deporder/graph.py"),
        ("t5_access_log", "accesslog/report.py"),
        ("t6_tree_manifest", "treemanifest/manifest.py"),
    ],
)
def test_early_zero_exit_from_imported_submission_does_not_pass(tmp_path, task, module):
    workspace = tmp_path / task
    shutil.copytree(FIXTURES / task, workspace)
    (workspace / module).write_text("import sys\nsys.exit(0)\n")

    verdict = _grade(task, workspace)

    assert verdict == {"status": "fail", "failure_reason": "wrong_answer"}
