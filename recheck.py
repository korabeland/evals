"""Re-run the current grader on kept workspaces and correct stale result rows.

Used when a check was cut short by infrastructure (for example a grader
timeout under load) rather than by the model's work. Each corrected row gets
";regraded=<date>" appended to its condition cell, so it can never be taken
for an original grade. Rows whose workspace is gone are left unchanged.
"""

from __future__ import annotations

import csv
import io
import os
import re
import shutil
import tempfile
from datetime import date, datetime
from pathlib import Path

import config
import grading
import resultslog
import runner

_MARKER = re.compile(r";regraded=[^;]*")


def workspace_of(notes: str) -> Path | None:
    """The kept workspace is the notes text before the first ';'."""
    first = (notes or "").split(";", 1)[0].strip()
    return Path(first) if first else None


def _row_to_line(header: list[str], row: dict) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerow([row.get(c, "") for c in header])
    return buf.getvalue()


def recheck(
    results_path: str | Path,
    pack: str,
    *,
    reason: str = "grader_timeout",
    dry_run: bool = False,
    today: str | None = None,
    tasks_dir: str | Path | None = None,
    out=print,
) -> int:
    results_path = Path(results_path)
    today = today or date.today().isoformat()
    tasks_dir = Path(tasks_dir) if tasks_dir else Path(__file__).resolve().parent / "tasks"
    if not results_path.is_file():
        out(f"error: results file not found: {results_path}")
        return 1
    packs = config.discover_packs(tasks_dir)
    if pack not in packs:
        out(f"error: unknown pack {pack!r}; valid packs: {', '.join(sorted(packs))}")
        return 1
    tasks = {t.id: t for t in runner._load_pack_tasks(packs[pack], None)}

    with results_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        header = list(reader.fieldnames or [])
        rows = list(reader)

    changed = unchanged = 0
    for row in rows:
        if row.get("task_pack") != pack or row.get("failure_reason") != reason:
            continue
        label = f"{row.get('run_id')} {row.get('model_tag')} {row.get('task')} rep {row.get('repetition_index')}"
        ws = workspace_of(row.get("notes", ""))
        task = tasks.get(row.get("task", ""))
        if ws is None or not ws.is_dir() or task is None:
            out(f"unchanged (workspace missing): {label}")
            unchanged += 1
            continue
        if dry_run:
            with tempfile.TemporaryDirectory() as temp_dir:
                grade_ws = Path(temp_dir) / ws.name
                shutil.copytree(ws, grade_ws)
                verdict = grading.grade(task, grade_ws)
        else:
            verdict = grading.grade(task, ws)
        out(
            f"{'would change' if dry_run else 'changed'}: {label}: "
            f"{row['status']}/{row['failure_reason']} -> {verdict.status}/{verdict.failure_reason} "
            f"({verdict.duration_s}s)"
        )
        changed += 1
        if dry_run:
            continue
        row["status"] = verdict.status
        row["failure_reason"] = verdict.failure_reason
        row["sampling_params"] = resultslog.with_grade_duration(
            row.get("sampling_params"), verdict.duration_s or 0.0
        )
        row["condition"] = _MARKER.sub("", row.get("condition") or "") + f";regraded={today}"

    out(f"{changed} row(s) {'would change' if dry_run else 'changed'}, {unchanged} unchanged (workspace missing)")
    if dry_run or not changed:
        return 0

    backup = results_path.with_name(
        f"{results_path.name}.bak-{datetime.now().strftime('%Y%m%dT%H%M%S')}"
    )
    shutil.copy2(results_path, backup)
    out(f"backup: {backup}")
    fd, tmp = tempfile.mkstemp(dir=results_path.parent, prefix=results_path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(_row_to_line(header, {c: c for c in header}))
            for row in rows:
                f.write(_row_to_line(header, row))
        os.replace(tmp, results_path)
    except BaseException:
        os.unlink(tmp)
        raise
    return 0
