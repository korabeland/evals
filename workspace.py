"""Per-run workspace isolation: a fresh system-temp dir per run, keep-on-fail.

The isolation guarantees are deliberately modest (origin "Isolation & metrics"):
a new dir per run means one run's leftovers can never fake another's result,
and system temp keeps a confused relative path safely off the real repo tree.
No containers, no git worktrees — the plainest thing that works.

Lifecycle: `create()` before the harness starts, `cleanup()` after grading.
Passing runs vanish (a 150-workspace sweep must not accumulate); failing runs
keep their workspace because it's the only place the *why* lives — the runner
records the kept path in the row's `notes` column.
"""

from __future__ import annotations

import shutil
import tempfile

import grading
from pathlib import Path


def create(task: grading.Task) -> Path:
    """Make a fresh workspace for one run and seed it with the task's inputs.

    Seeds are copied in flat, by basename — a task that declares
    `seeds = ["data/input.csv"]` produces `<ws>/input.csv`, matching what
    the task prompt tells the agent to expect at the workspace root.
    """
    ws = Path(tempfile.mkdtemp(prefix="evalrun-"))
    try:
        for seed in task.seed_paths:
            seed = Path(seed)
            if seed.is_dir():
                shutil.copytree(seed, ws / seed.name)
            else:
                shutil.copy(seed, ws / seed.name)
    except Exception:
        # A half-seeded workspace is useless and untracked — don't leak it.
        shutil.rmtree(ws, ignore_errors=True)
        raise
    return ws


def cleanup(ws_path: str | Path, passed: bool) -> Path | None:
    """Delete the workspace on pass; keep it (and return its path) otherwise.

    The returned path is what the runner writes into `notes` so a failing
    run's half-written files can be inspected later. Returns None on pass —
    there's nothing left to point at.
    """
    ws_path = Path(ws_path)
    if passed:
        shutil.rmtree(ws_path, ignore_errors=True)
        return None
    return ws_path
