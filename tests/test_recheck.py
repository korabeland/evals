"""Page checker headroom: limit reaches the grader, duration is recorded, recheck corrects rows."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import grading
import recheck
import resultslog
from tasks.web_build import grader_support

ROOT = Path(__file__).resolve().parents[1]
V4 = ROOT / "tasks" / "playground_build_v4"
FIXTURE = ROOT / "tests" / "fixtures" / "playground_build_v4" / "bay_bottle"
PAGE_TASKS = sorted(
    p.parent for pack in ("v4", "v5", "v5_1") for p in (ROOT / "tasks" / f"playground_build_{pack}").glob("*/grade.py")
)


def test_every_page_grader_passes_the_playground_limit_and_outer_limit_leaves_room():
    stub = (
        "import json, runpy, sys\n"
        "import web_build.grader_support as gs\n"
        "gs.grade = lambda ws, **kw: {'seen': kw['timeout_s']}\n"
        "runpy.run_path(sys.argv[1], run_name='__main__')\n"
    )
    for task in PAGE_TASKS:
        out = subprocess.run(
            [sys.executable, "-c", f"import sys; sys.path.insert(0, {str(ROOT / 'tasks')!r}); sys.argv = ['x', '.'];" + stub.replace("sys.argv[1]", repr(str(task / "grade.py")))],
            capture_output=True, text=True, timeout=60,
        )
        assert out.returncode == 0, out.stderr
        assert json.loads(out.stdout)["seen"] == grader_support.PLAYGROUND_GRADER_TIMEOUT_SECONDS, task
        assert grading.load_task(task).timeout_s >= grader_support.PLAYGROUND_GRADER_TIMEOUT_SECONDS + 10, task
    assert PAGE_TASKS


def test_grade_records_duration(tmp_path):
    task_dir = tmp_path / "t"
    task_dir.mkdir()
    (task_dir / "task.toml").write_text(
        'id = "t"\nprompt = "p.md"\nartifacts = []\ntimeout_s = 20\nseeds = []\n'
    )
    (task_dir / "p.md").write_text("x")
    (task_dir / "grade.py").write_text(
        'import time, json\ntime.sleep(0.3)\nprint(json.dumps({"status": "pass"}))\n'
    )
    verdict = grading.grade(grading.load_task(task_dir), tmp_path)
    assert verdict.status == "pass"
    assert 0.3 <= verdict.duration_s < 10


def test_with_grade_duration_keeps_existing_json_and_old_rows_load(tmp_path):
    merged = json.loads(resultslog.with_grade_duration('{"protocol": 3}', 12.34))
    assert merged == {"protocol": 3, "grade_duration_s": 12.34}
    assert json.loads(resultslog.with_grade_duration("", 1.0)) == {"grade_duration_s": 1.0}
    assert json.loads(resultslog.with_grade_duration("not json", 1.0)) == {"grade_duration_s": 1.0}
    path = tmp_path / "r.csv"
    resultslog.append(path, {"run_id": "a", "status": "pass",
                             "sampling_params": resultslog.with_grade_duration(None, 2.5)})
    assert resultslog.read(path)[0]["status"] == "pass"


def _write_results(path, rows):
    for row in rows:
        resultslog.append(path, row)


def _row(run_id, notes, reason="grader_timeout", task="t4_bottle_breeze"):
    return {"run_id": run_id, "model_tag": "m", "task_pack": "playground-build-v4",
            "task": task, "repetition_index": 0, "status": "fail", "failure_reason": reason,
            "condition": "protocol=3", "sampling_params": '{"protocol": 3}', "notes": notes}


def test_recheck_flips_row_marks_it_and_leaves_missing_workspace(tmp_path):
    ws = tmp_path / "ws"
    shutil.copytree(FIXTURE, ws)
    results = tmp_path / "results.csv"
    _write_results(results, [
        _row("flip", f"{ws}; sandbox denied write: /x"),
        _row("gone", str(tmp_path / "missing")),
        _row("other", str(ws), reason="wrong_answer"),
    ])
    lines = []
    assert recheck.recheck(results, "playground-build-v4", today="2026-11-21", out=lines.append) == 0
    rows = {r["run_id"]: r for r in resultslog.read(results)}
    assert rows["flip"]["status"] == "pass"
    assert rows["flip"]["failure_reason"] is None
    assert rows["flip"]["condition"] == "protocol=3;regraded=2026-11-21"
    assert json.loads(rows["flip"]["sampling_params"])["grade_duration_s"] > 0
    assert json.loads(rows["flip"]["sampling_params"])["protocol"] == 3
    assert rows["flip"]["notes"].startswith(str(ws))
    assert rows["gone"]["failure_reason"] == "grader_timeout"
    assert rows["gone"]["condition"] == "protocol=3"
    assert rows["other"]["failure_reason"] == "wrong_answer"
    assert rows["other"]["condition"] == "protocol=3"
    assert any("workspace missing" in line for line in lines)
    backups = list(tmp_path.glob("results.csv.bak-*"))
    assert len(backups) == 1
    assert "regraded" not in backups[0].read_text()


def test_recheck_dry_run_writes_nothing(tmp_path):
    ws = tmp_path / "ws"
    shutil.copytree(FIXTURE, ws)
    results = tmp_path / "results.csv"
    _write_results(results, [_row("flip", str(ws))])
    before = results.read_bytes()
    workspace_before = {
        path.relative_to(ws): (path.read_bytes() if path.is_file() else None)
        for path in ws.rglob("*")
    }
    lines = []
    assert recheck.recheck(results, "playground-build-v4", dry_run=True, out=lines.append) == 0
    assert results.read_bytes() == before
    workspace_after = {
        path.relative_to(ws): (path.read_bytes() if path.is_file() else None)
        for path in ws.rglob("*")
    }
    assert workspace_after == workspace_before
    assert not list(tmp_path.glob("results.csv.bak-*"))
    assert any("would change" in line and "pass" in line for line in lines)
