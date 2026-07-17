"""Direct-call benchmarks (unit U9) — harness = "direct", no workspace.

speed_bench.py and tool_bench.py each expose a `run(entry, results_path, ...)`
function called by the `bench` CLI subcommand. Unlike coding-pack tasks, a
bench talks to the model API directly: there's no harness subprocess, no
temp-dir workspace, and no grading engine — the whole cell is one function
call, which is why benches are a separate CLI subcommand rather than a route
through runner.run's matrix loop.
"""

from __future__ import annotations

from datetime import datetime, timezone


def base_row(entry, run_id: str, commit: str, task: str, condition: str) -> dict:
    """The identity/dimension columns every bench row shares.

    Both benches write the same base row apart from the task value, so the
    builder lives here rather than as a copy in each module — one place to
    keep in sync with resultslog.COLUMNS.
    """
    return {
        "run_id": run_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model_tag": entry.tag,
        "backend_type": entry.backend_type,
        "backend_name": entry.backend,
        "harness": "direct",
        "task_pack": "benches",
        "task_pack_version": "1",
        "task": task,
        "repetition_index": 0,
        "context_length": entry.context_length,
        "temperature": entry.temperature,
        "thinking": entry.thinking,
        "suite_commit": commit,
        "condition": condition,
    }
