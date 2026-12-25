"""The report command: which (model, harness) pair wins?

Reads the whole results log and prints a plain fixed-width comparison table.
Measurement identity prevents changed execution conditions from being pooled;
comparison identity permits advice across harnesses with common settings.
Aggregation is plain dict loops over the in-memory row list (readable
end-to-end, no pandas) -- at this suite's scale that is plenty fast.
"""

from __future__ import annotations

import math
import re
import json
import sys
import tomllib
from collections import defaultdict
from pathlib import Path
from typing import IO

import ratings as ratings_file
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


def _median(values: list[float | int]) -> float | None:
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    middle = len(values) // 2
    return values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2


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


def _run_parameters(row):
    try:
        parameters = json.loads(row.get("sampling_params") or "{}")
    except (TypeError, ValueError):
        return {}
    return parameters if isinstance(parameters, dict) else {}


def _settings_identity(row):
    parameters = _run_parameters(row)
    effective = parameters.get("effective", row)
    values = []
    for key in ("temperature", "thinking", "context_length", "max_tokens"):
        value = effective.get(key)
        if key == "thinking":
            value = "on" if value is True else "off" if value is False else value
        values.append(value)
    return tuple(values)


# Markers that describe one run, not its setup, never split a cell: re-graded later,
# finished past the time limit, or context limit not confirmed (Ollama reports a loaded
# model's limit only after its first request, so a session's first run can carry it alone).
_PER_RUN_MARKER = re.compile(
    r";(?:(?:regraded|finished_late)=[^;]*|context_enforcement=unconfirmed:model-parameter(?=;|$))"
)


def _condition_identity(row):
    condition = _PER_RUN_MARKER.sub("", row.get("condition") or "")
    return condition or "historical"


def _measurement_identity(row):
    parameters = _run_parameters(row)
    return tuple(
        row.get(key)
        for key in (
            "model_tag",
            "harness",
            "task_pack",
            "task_pack_version",
            "backend_name",
            "model_digest",
            "harness_version",
        )
    ) + (
        tier_for(row),
        _condition_identity(row),
        parameters.get("route"),
        json.dumps(parameters.get("agent_timeouts"), sort_keys=True),
        _settings_identity(row),
        json.dumps(parameters.get("effective", {}).get("sampling"), sort_keys=True),
    )


# What each part of _measurement_identity is, in its order, for naming a difference.
_MEASUREMENT_PARTS = (
    "model", "agent", "task set", "task set version", "server", "model file",
    "agent version", "tier", "run rules", "server address", "time limits",
    "model settings", "sampling",
)


def group_by_setup(rows: list[dict]) -> dict[tuple, list[dict]]:
    """Rows that may share one score, for the text report and the scorecard page."""
    grouped = defaultdict(list)
    for row in rows:
        grouped[_measurement_identity(row)].append(row)
    return dict(grouped)


def setup_differences(a: tuple, b: tuple) -> list[str]:
    """Plain names of what separates two group_by_setup keys."""
    return [
        name
        for name, x, y in zip(_MEASUREMENT_PARTS, a, b, strict=True)
        if x != y
    ]


def pass_interval(passes: int, runs: int) -> list[float]:
    """The 95% Wilson interval of a pass rate over at least one scored run."""
    z = 1.959963984540054
    fraction = passes / runs
    centre = (fraction + z * z / (2 * runs)) / (1 + z * z / runs)
    radius = (
        z
        * math.sqrt(fraction * (1 - fraction) / runs + z * z / (4 * runs**2))
        / (1 + z * z / runs)
    )
    return [max(0, centre - radius), min(1, centre + radius)]


def _comparison_identity(row):
    parameters = _run_parameters(row)
    return (
        row.get("task_pack"),
        row.get("task_pack_version"),
        tier_for(row),
        row.get("backend_name"),
        parameters.get("route"),
        json.dumps(parameters.get("agent_timeouts"), sort_keys=True),
        parameters.get("protocol") or _condition_identity(row),
        _settings_identity(row),
        json.dumps(parameters.get("effective", {}).get("sampling"), sort_keys=True),
    )


def _mini_failfast(row):
    """The row's fail-fast setting, or None for a harness that has no such option."""
    if row.get("harness") != "mini-swe-agent":
        return None
    overrides = _run_parameters(row).get("overrides")
    return isinstance(overrides, dict) and bool(
        overrides.get("mini_failfast_after_cancel")
    )


def _build_cell(key: tuple[str, str], rows_in_cell: list[dict]) -> dict:
    """Aggregate one (model_tag, harness) cell's rows into report fields.

    `status=error` rows are excluded from every aggregate (origin: errors
    are not valid measurements) except the last-run date, which reflects
    the most recent activity on the cell regardless of outcome.
    """
    model_tag, harness = key[:2]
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
    median_ollama_tokps = _median([r.get("ollama_tokens_per_sec") for r in valid])
    mean_mem = _mean([r.get("peak_memory_mb") for r in valid])
    total_cost = _sum_or_none([r.get("cost_usd") for r in valid])

    last_run = max(r.get("timestamp") or "" for r in rows_in_cell)
    last_run_date = last_run[:10] if last_run else None

    backend_source = valid[0] if valid else rows_in_cell[0]
    is_local = backend_source.get("backend_type") == "local"

    interval = pass_interval(passes, valid_runs) if valid_runs else None
    walls = [r.get("wall_time_s") for r in valid]
    seconds_per_pass = (
        sum(walls) / passes if passes and all(w is not None for w in walls) else None
    )
    parameters = _run_parameters(rows_in_cell[0])
    schedule = parameters.get("agent_timeouts") or {}
    expected_tasks = schedule
    if (
        not schedule
        and rows_in_cell[0].get("task_pack") == "coding-python"
        and rows_in_cell[0].get("task_pack_version") in ("1", "2")
    ):
        expected_tasks = [
            tomllib.loads(manifest.read_text())["id"]
            for manifest in (Path(__file__).parent / "tasks" / "coding_python").glob(
                "*/task.toml"
            )
        ]
    counts = {
        task: 0
        for task in expected_tasks
        if tier_for({**rows_in_cell[0], "task": task}) == tier_for(rows_in_cell[0])
    }
    counts.update({r.get("task"): 0 for r in rows_in_cell})
    for r in valid:
        counts[r.get("task")] += 1
    failures = defaultdict(int)
    for row in valid:
        if row.get("status") == "fail":
            failures[row.get("failure_reason") or "unspecified"] += 1
    measurement = {
        key: rows_in_cell[0].get(key) for key in ("model_digest", "harness_version")
    }
    measurement.update(
        zip(
            ("temperature", "thinking", "context_length", "max_tokens"),
            _settings_identity(rows_in_cell[0]),
        )
    )
    measurement["sampling"] = parameters.get("effective", {}).get("sampling")
    measurement.update(
        route=parameters.get("route"), agent_timeouts=parameters.get("agent_timeouts")
    )
    return {
        "pack": rows_in_cell[0].get("task_pack"),
        "pack_version": rows_in_cell[0].get("task_pack_version"),
        "tier": tier_for(rows_in_cell[0]),
        "condition": _condition_identity(rows_in_cell[0]),
        "comparison_identity": _comparison_identity(rows_in_cell[0]),
        "mini_failfast": _mini_failfast(rows_in_cell[0]),
        "measurement": measurement,
        "interval": interval,
        "seconds_per_pass": seconds_per_pass,
        "min_reps": min(counts.values(), default=0) if expected_tasks else 0,
        "model_tag": model_tag,
        "harness": harness,
        "is_local": is_local,
        "passes": passes,
        "valid_runs": valid_runs,
        "pass_fraction": pass_fraction,
        "pass_str": pass_str,
        "mean_tokps": mean_tokps,
        "median_ollama_tokps": median_ollama_tokps,
        "mean_mem": mean_mem,
        "total_cost": total_cost,
        "last_run_date": last_run_date,
        "error_count": error_count,
        "failures": dict(sorted(failures.items())),
    }


def _sort_key(cell: dict) -> tuple:
    # Ranking uses seconds per pass to charge failed attempts as well as successes.
    # Cells with no valid measurements sort last.
    pass_rank = cell["pass_fraction"] if cell["pass_fraction"] is not None else -1
    speed = (
        cell["seconds_per_pass"]
        if cell["seconds_per_pass"] is not None
        else float("inf")
    )
    return (-pass_rank, speed)


def _close_call_notice(cells: list[dict]) -> str | None:
    """Close-call rule: when the top two *local* cells (in ranked order)
    are within one task's worth of pass rate (<=20 points) of each other,
    recommend re-running both contenders at N=5 before deciding.

    The fixed 20-point threshold retains the smoke pack's one-task rule.
    Advice clears only after every scheduled task in both contenders has
    five scored attempts, including tasks absent from the supplied rows.
    """
    local_cells = [c for c in cells if c["is_local"] and c["pass_fraction"] is not None]
    if len(local_cells) < 2:
        return None

    top, runner_up = local_cells[0], local_cells[1]
    if top["min_reps"] >= 5 and runner_up["min_reps"] >= 5:
        return None
    gap = abs(top["pass_fraction"] - runner_up["pass_fraction"]) * 100
    if gap > 20:
        return None

    return (
        f"close call: {top['model_tag']}/{top['harness']} and "
        f"{runner_up['model_tag']}/{runner_up['harness']} are within "
        f"{gap:.0f} points of each other on this data -- re-run both "
        "at N=5 before deciding."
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


def tier_for(row):
    match = (
        re.match(r"t([0-4])_", row.get("task") or "")
        if row.get("task_pack") == "coding-python-ladder"
        else None
    )
    return (
        "T" + match.group(1)
        if match
        else "T0"
        if row.get("task_pack") == "coding-python"
        else "bench"
    )


def _render_table(cells: list[dict]) -> list[str]:
    w = _COL_WIDTHS
    header = (
        f"{'model':<{w['model']}} {'harness':<{w['harness']}} {'local':<{w['local']}} "
        f"{'pass':<{w['pass']}} {'tok/s':<{w['tokps']}} {'mem(MB)':<{w['mem']}} "
        f"{'cost($)':<{w['cost']}} {'last run':<{w['last_run']}}"
    )
    header += "  Ollama tok/s  95% interval  seconds/pass  pack/version tier condition"
    lines = [header]
    for c in cells:
        lines.append(
            f"{c['model_tag']:<{w['model']}} {c['harness']:<{w['harness']}} "
            f"{('local' if c['is_local'] else ''):<{w['local']}} "
            f"{c['pass_str']:<{w['pass']}} "
            f"{_blank(c['mean_tokps'], '{:.1f}'):<{w['tokps']}} "
            f"{_blank(c['mean_mem'], '{:.0f}'):<{w['mem']}} "
            f"{_blank(c['total_cost'], '{:.2f}'):<{w['cost']}} "
            f"{_blank(c['last_run_date']):<{w['last_run']}} "
            f"{_blank(c['median_ollama_tokps'], '{:.1f}'):>12} "
            + (
                f"{c['interval'][0]:.1%}..{c['interval'][1]:.1%}"
                if c["interval"]
                else ""
            )
            + f"  {_blank(c['seconds_per_pass'], '{:.1f}')}  {_blank(c['pack'])}/{_blank(c['pack_version'])} {c['tier']} {c['condition']}"
            + " "
            + json.dumps(c["measurement"], sort_keys=True)
        )
        if c["failures"]:
            lines.append(
                "  failures: "
                + ", ".join(
                    f"{reason}={count}" for reason, count in c["failures"].items()
                )
            )
    return lines


def _aggregate(rows: list[dict]) -> dict:
    """Group filtered rows into cells and compute the notices, once, for
    both renderers (table and json) - the numbers can never diverge between
    formats because they come from this single place.

    Bench rows (harness == "direct") are aggregated the same way but kept
    out of `cells`: a direct API call isn't a (model, harness) pair, so it
    must not compete in the ranking or trigger the close-call rule. They
    come back separately as `benches` so the data stays visible.
    """
    all_cells = [_build_cell(key, cell_rows) for key, cell_rows in group_by_setup(rows).items()]
    cells = [c for c in all_cells if c["harness"] != "direct"]
    benches = [c for c in all_cells if c["harness"] == "direct"]
    cells.sort(key=_sort_key)
    benches.sort(key=_sort_key)

    def identity(r):
        return _measurement_identity(r) + (r.get("task"), r.get("repetition_index"))

    error_rows = [
        r
        for r in rows
        if r.get("status") == "error"
        and not any(
            identity(later) == identity(r)
            and later.get("status") in ("pass", "fail")
            and (later.get("timestamp") or "") > (r.get("timestamp") or "")
            for later in rows
        )
    ]
    comparable = defaultdict(list)
    for c in cells:
        comparable[c["comparison_identity"]].append(c)
    notices = {}  # a dict drops repeats while keeping order
    for group in comparable.values():
        failfast_ran = any(c["mini_failfast"] for c in group)
        for setting in (False, True) if failfast_ran else (False,):
            notice = _close_call_notice(
                [c for c in group if c["mini_failfast"] in (None, setting)]
            )
            if notice:
                notices[notice] = None
    return {
        "cells": cells,
        "benches": benches,
        "error_notice": _error_notice(error_rows),
        "close_call": "\n".join(notices) or None,
    }


def _render_report(agg: dict, out: IO[str]) -> None:
    for line in _render_table(agg["cells"]):
        print(line, file=out)

    if agg["benches"]:
        print("", file=out)
        print(
            "direct benches (not ranked -- harness=direct rows are model "
            "calls without an agent):",
            file=out,
        )
        for line in _render_table(agg["benches"]):
            print(line, file=out)

    if agg["error_notice"]:
        print(agg["error_notice"], file=out)
    if agg["close_call"]:
        print(agg["close_call"], file=out)


def _cell_to_json(cell: dict) -> dict:
    return {
        "pack": cell["pack"],
        "pack_version": cell["pack_version"],
        "tier": cell["tier"],
        "condition": cell["condition"],
        "measurement": cell["measurement"],
        "pass_rate_interval_95": cell["interval"],
        "seconds_per_passing_run": cell["seconds_per_pass"],
        "model_tag": cell["model_tag"],
        "harness": cell["harness"],
        "local": cell["is_local"],
        "passes": cell["passes"],
        "valid_runs": cell["valid_runs"],
        "pass_rate": cell["pass_fraction"],
        "decode_tps_mean": cell["mean_tokps"],
        "ollama_tokens_per_sec_median": cell["median_ollama_tokps"],
        "peak_memory_mb_mean": cell["mean_mem"],
        "cost_usd_sum": cell["total_cost"],
        "last_run": cell["last_run_date"],
        "errors": cell["error_count"],
        "failures": cell["failures"],
    }


def _render_json(agg: dict, out: IO[str]) -> None:
    payload = {
        "cells": [_cell_to_json(c) for c in agg["cells"]],
        "benches": [_cell_to_json(c) for c in agg["benches"]],
        "error_notice": agg["error_notice"],
        "close_call": agg["close_call"],
    }
    if agg.get("ratings"):
        payload["ratings"] = agg["ratings"]
    print(json.dumps(payload, indent=2), file=out)


def run(
    pack: str | None = None,
    since: str | None = None,
    until: str | None = None,
    path: str | Path = DEFAULT_LOG_PATH,
    out: IO[str] | None = None,
    fmt: str = "table",
    ratings_path: str | Path | None = None,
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
            if not Path(path).exists():
                print(
                    f"{Path(path).name} is made by your first run. "
                    "For the published results: python3 cli.py report --results results.csv",
                    file=out,
                )
        return 0

    agg = _aggregate(rows)
    # A person's scores live in their own file; they are only joined here.
    rated = ratings_file.summarize(rows, ratings_file.read(ratings_path)) if ratings_path else None
    if fmt == "json":
        if rated and rated["groups"]:
            agg["ratings"] = rated
        _render_json(agg, out)
    else:
        _render_report(agg, out)
        if rated and rated["groups"]:
            print("", file=out)
            print("ratings by a person (pass rate next to the average overall score):", file=out)
            for group in rated["groups"]:
                pack = group["task_pack"]
                if group["task_pack_version"]:
                    pack += f" v{group['task_pack_version']}"
                print(f"  {pack:<32} {group['model_tag']:<28} {group['task']:<24} {ratings_file.describe(group)}", file=out)
            if rated["unmatched"]:
                print(f"  {rated['unmatched']} rating(s) match no result row in this report.", file=out)
    return 0
