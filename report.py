"""The report command: answers F2 ("which (model, harness) pair wins?").

Reads the whole results log (resultslog.read), groups rows into
(model_tag, harness) cells, and prints a plain fixed-width comparison table.
Aggregation is plain dict loops over the in-memory row list (R13: readable
end-to-end, no pandas) -- at this suite's scale that is plenty fast.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import IO

import resultslog

DEFAULT_LOG_PATH = resultslog.DEFAULT_PATH

# Column widths for the fixed-width text table.
_COL_WIDTHS = {
    "model": 22,
    "harness": 10,
    "local": 6,
    "pass": 16,
    "tokps": 8,
    "mem": 9,
    "cost": 9,
    "last_run": 10,
}


def _mean(values: list[float | int]) -> float | None:
    values = [v for v in values if v is not None]
    if not values:
        return None
    return sum(values) / len(values)


def _sum_or_none(values: list[float | int]) -> float | None:
    values = [v for v in values if v is not None]
    if not values:
        return None
    return sum(values)


def _filter_rows(
    rows: list[dict], pack: str | None, since: str | None, until: str | None
) -> list[dict]:
    """Apply --pack/--since/--until. since/until compare against the date
    part (first 10 chars, YYYY-MM-DD) of the ISO 8601 timestamp column."""
    out = []
    for row in rows:
        if pack is not None and row.get("task_pack") != pack:
            continue
        timestamp = row.get("timestamp") or ""
        date_part = timestamp[:10]
        if since is not None and date_part < since:
            continue
        if until is not None and date_part > until:
            continue
        out.append(row)
    return out


def _build_cell(key: tuple[str, str], rows_in_cell: list[dict]) -> dict:
    """Aggregate one (model_tag, harness) cell's rows into report fields.

    `status=error` rows are excluded from every aggregate (origin: errors
    are not valid measurements) except the last-run date, which reflects
    the most recent activity on the cell regardless of outcome.
    """
    model_tag, harness = key
    valid = [r for r in rows_in_cell if r.get("status") != "error"]
    error_count = len(rows_in_cell) - len(valid)

    passes = sum(1 for r in valid if r.get("status") == "pass")
    valid_runs = len(valid)
    pass_fraction = passes / valid_runs if valid_runs else None
    if pass_fraction is None:
        pass_str = f"{passes}/{valid_runs}"
    else:
        pass_str = f"{passes}/{valid_runs} ({round(pass_fraction * 100)}%)"

    mean_tokps = _mean([r.get("decode_tokens_per_sec") for r in valid])
    mean_mem = _mean([r.get("peak_memory_mb") for r in valid])
    total_cost = _sum_or_none([r.get("cost_usd") for r in valid])

    last_run = max(r.get("timestamp") or "" for r in rows_in_cell)
    last_run_date = last_run[:10] if last_run else None

    backend_source = valid[0] if valid else rows_in_cell[0]
    is_local = backend_source.get("backend_type") == "local"

    return {
        "model_tag": model_tag,
        "harness": harness,
        "is_local": is_local,
        "passes": passes,
        "valid_runs": valid_runs,
        "pass_fraction": pass_fraction,
        "pass_str": pass_str,
        "mean_tokps": mean_tokps,
        "mean_mem": mean_mem,
        "total_cost": total_cost,
        "last_run_date": last_run_date,
        "error_count": error_count,
    }


def _sort_key(cell: dict) -> tuple:
    # F2: pass rate desc, mean decode tok/s desc as tiebreak. Cells with no
    # valid runs at all (pass_fraction is None) sort last.
    pass_rank = cell["pass_fraction"] if cell["pass_fraction"] is not None else -1
    tokps_rank = cell["mean_tokps"] if cell["mean_tokps"] is not None else float("-inf")
    return (-pass_rank, -tokps_rank)


def _close_call_notice(cells: list[dict]) -> str | None:
    """F2 close-call rule: when the top two *local* cells (in ranked order)
    are within one task's worth of pass rate (<=20 points) of each other,
    recommend re-running both contenders at N=5 before deciding.

    Trigger is deliberately simple: just the raw percentage-point gap
    between the top two local cells, regardless of how many repetitions
    back each fraction -- <=20 points is "one task out of five" whether
    that five is a single sweep or an aggregate across many.
    """
    local_cells = [c for c in cells if c["is_local"] and c["pass_fraction"] is not None]
    if len(local_cells) < 2:
        return None

    top, runner_up = local_cells[0], local_cells[1]
    gap = abs(top["pass_fraction"] - runner_up["pass_fraction"]) * 100
    if gap > 20:
        return None

    return (
        f"close call: {top['model_tag']}/{top['harness']} and "
        f"{runner_up['model_tag']}/{runner_up['harness']} are within "
        f"{gap:.0f} points of each other on this data -- re-run both "
        "at N=5 before deciding (R14)."
    )


def _error_notice(error_rows: list[dict]) -> str | None:
    if not error_rows:
        return None
    combos = []
    for row in error_rows:
        combo = f"{row.get('model_tag')}×{row.get('harness')}×{row.get('task') or ''}"
        if combo not in combos:
            combos.append(combo)
    return f"{len(error_rows)} error rows excluded (infra-invalid) -- re-run: {', '.join(combos)}"


def _blank(value, fmt: str = "{}") -> str:
    return "" if value is None else fmt.format(value)


def _render_table(cells: list[dict]) -> list[str]:
    w = _COL_WIDTHS
    header = (
        f"{'model':<{w['model']}} {'harness':<{w['harness']}} {'local':<{w['local']}} "
        f"{'pass':<{w['pass']}} {'tok/s':<{w['tokps']}} {'mem(MB)':<{w['mem']}} "
        f"{'cost($)':<{w['cost']}} {'last run':<{w['last_run']}}"
    )
    lines = [header]
    for c in cells:
        lines.append(
            f"{c['model_tag']:<{w['model']}} {c['harness']:<{w['harness']}} "
            f"{('local' if c['is_local'] else ''):<{w['local']}} "
            f"{c['pass_str']:<{w['pass']}} "
            f"{_blank(c['mean_tokps'], '{:.1f}'):<{w['tokps']}} "
            f"{_blank(c['mean_mem'], '{:.0f}'):<{w['mem']}} "
            f"{_blank(c['total_cost'], '{:.2f}'):<{w['cost']}} "
            f"{_blank(c['last_run_date']):<{w['last_run']}}"
        )
    return lines


def _aggregate(rows: list[dict]) -> dict:
    """Group filtered rows into cells and compute the notices, once, for
    both renderers (table and json) - the numbers can never diverge between
    formats because they come from this single place.

    Bench rows (harness == "direct") are aggregated the same way but kept
    out of `cells`: a direct API call isn't a daily-driver candidate, so it
    must not compete in the F2 ranking or trigger the close-call rule. They
    come back separately as `benches` so the data stays visible.
    """
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in rows:
        grouped[(row.get("model_tag"), row.get("harness"))].append(row)

    all_cells = [_build_cell(key, cell_rows) for key, cell_rows in grouped.items()]
    cells = [c for c in all_cells if c["harness"] != "direct"]
    benches = [c for c in all_cells if c["harness"] == "direct"]
    cells.sort(key=_sort_key)
    benches.sort(key=_sort_key)

    error_rows = [r for r in rows if r.get("status") == "error"]
    return {
        "cells": cells,
        "benches": benches,
        "error_notice": _error_notice(error_rows),
        "close_call": _close_call_notice(cells),
    }


def _render_report(agg: dict, out: IO[str]) -> None:
    for line in _render_table(agg["cells"]):
        print(line, file=out)

    if agg["benches"]:
        print("", file=out)
        print("direct benches (not ranked -- harness=direct rows never "
              "compete for daily driver):", file=out)
        for line in _render_table(agg["benches"]):
            print(line, file=out)

    if agg["error_notice"]:
        print(agg["error_notice"], file=out)
    if agg["close_call"]:
        print(agg["close_call"], file=out)


def _cell_to_json(cell: dict) -> dict:
    return {
        "model_tag": cell["model_tag"],
        "harness": cell["harness"],
        "local": cell["is_local"],
        "passes": cell["passes"],
        "valid_runs": cell["valid_runs"],
        "pass_rate": cell["pass_fraction"],
        "decode_tps_mean": cell["mean_tokps"],
        "peak_memory_mb_mean": cell["mean_mem"],
        "cost_usd_sum": cell["total_cost"],
        "last_run": cell["last_run_date"],
        "errors": cell["error_count"],
    }


def _render_json(agg: dict, out: IO[str]) -> None:
    payload = {
        "cells": [_cell_to_json(c) for c in agg["cells"]],
        "benches": [_cell_to_json(c) for c in agg["benches"]],
        "error_notice": agg["error_notice"],
        "close_call": agg["close_call"],
    }
    print(json.dumps(payload, indent=2), file=out)


def run(
    pack: str | None = None,
    since: str | None = None,
    until: str | None = None,
    path: str | Path = DEFAULT_LOG_PATH,
    out: IO[str] | None = None,
    fmt: str = "table",
) -> int:
    """Print the comparison report for the given filters. Returns an exit
    code. fmt is "table" (fixed-width text, the default) or "json" (one
    machine-readable dump of the same aggregation)."""
    if out is None:
        out = sys.stdout

    rows = resultslog.read(path)
    rows = _filter_rows(rows, pack=pack, since=since, until=until)
    if not rows:
        if fmt == "json":
            _render_json(
                {"cells": [], "benches": [], "error_notice": None, "close_call": None},
                out,
            )
        else:
            print("no runs yet", file=out)
        return 0

    agg = _aggregate(rows)
    if fmt == "json":
        _render_json(agg, out)
    else:
        _render_report(agg, out)
    return 0
