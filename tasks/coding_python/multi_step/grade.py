"""Grader for the multi_step task.

Two artifacts, two probes:
  1. Import <workspace>/stats.py and call both functions against the seed
     sales.csv (which is present in the workspace as sales.csv) - checks
     stats.py itself is correct.
  2. Parse <workspace>/report.txt and check its two lines match the same
     hand-computed figures - the cross-file dependency probe. stats.py can
     be perfect while report.txt is stale (hand-typed, or produced by an
     earlier broken version) - that must still fail.

Hand-computed against tasks/coding_python/multi_step/seed/sales.csv:
total revenue = 334.00, top product = "gizmo".

Usage: python3 grade.py <workspace_dir>

Prints exactly one JSON verdict line to stdout and exits 0 in every graded
case. A nonzero exit means this script itself crashed, which the grading
engine treats as an infra error (grader_crash), not a model failure.
"""

import contextlib
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

EXPECTED_REVENUE = 334.00
EXPECTED_TOP_PRODUCT = "gizmo"
REVENUE_TOLERANCE = 0.01


def _verdict(status: str, failure_reason: str = "") -> dict:
    return {"status": status, "failure_reason": failure_reason}


def _load_module(module_path: Path):
    spec = importlib.util.spec_from_file_location("stats", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # may raise on syntax errors / exceptions
    return module


def _parse_report(report_path: Path) -> dict[str, str] | None:
    """Parse report.txt into {key: value}. Returns None if the file doesn't
    match the exact two-line `key=value` format (a formatting violation is
    treated the same as a wrong figure - both are wrong_answer)."""
    content = report_path.read_text()
    lines = [line for line in content.splitlines() if line.strip()]
    if len(lines) != 2:
        return None

    fields: dict[str, str] = {}
    for line in lines:
        if "=" not in line:
            return None
        key, _, value = line.partition("=")
        fields[key.strip()] = value.strip()

    if set(fields) != {"total_revenue", "top_product"}:
        return None
    return fields


def main() -> None:
    workspace_dir = Path(sys.argv[1])
    stats_path = workspace_dir / "stats.py"
    report_path = workspace_dir / "report.txt"
    csv_path = workspace_dir / "sales.csv"

    if not stats_path.is_file() or not report_path.is_file():
        print(json.dumps(_verdict("fail", "no_artifact")))
        return

    # Model code runs in-process here: redirect its stdout to stderr so a
    # stray print() can't pollute the verdict line, and catch BaseException
    # so a sys.exit()/KeyboardInterrupt from model code grades as a crash
    # instead of killing this grader (which would look like an infra error).
    try:
        with contextlib.redirect_stdout(sys.stderr):
            module = _load_module(stats_path)
    except BaseException:
        print(json.dumps(_verdict("fail", "crash")))
        return

    try:
        with contextlib.redirect_stdout(sys.stderr):
            revenue = module.total_revenue(str(csv_path))
            top = module.top_product(str(csv_path))
        assert abs(revenue - EXPECTED_REVENUE) <= REVENUE_TOLERANCE, (
            f"total_revenue = {revenue!r}, expected ~{EXPECTED_REVENUE}"
        )
        # A second CSV at an unrelated path defeats constants and ignored arguments.
        with tempfile.TemporaryDirectory(prefix="hidden-sales-") as hidden:
            second = Path(hidden) / "different.csv"
            second.write_text("product,quantity,unit_price\nbolt,3,2.50\nnut,7,1.00\nbolt,2,4.00\n")
            with contextlib.redirect_stdout(sys.stderr):
                assert abs(module.total_revenue(str(second)) - 22.5) < 0.0001
                assert module.top_product(str(second)) == "bolt"
        assert top == EXPECTED_TOP_PRODUCT, (
            f"top_product = {top!r}, expected {EXPECTED_TOP_PRODUCT!r}"
        )
    except AssertionError:
        print(json.dumps(_verdict("fail", "wrong_answer")))
        return
    except BaseException:
        # Includes SystemExit/KeyboardInterrupt raised by model code mid-call.
        print(json.dumps(_verdict("fail", "crash")))
        return

    fields = _parse_report(report_path)
    if fields is None:
        print(json.dumps(_verdict("fail", "wrong_answer")))
        return

    try:
        report_revenue = float(fields["total_revenue"])
    except ValueError:
        print(json.dumps(_verdict("fail", "wrong_answer")))
        return

    if abs(report_revenue - EXPECTED_REVENUE) > REVENUE_TOLERANCE:
        print(json.dumps(_verdict("fail", "wrong_answer")))
        return
    if fields["top_product"] != EXPECTED_TOP_PRODUCT:
        print(json.dumps(_verdict("fail", "wrong_answer")))
        return

    print(json.dumps(_verdict("pass")))


if __name__ == "__main__":
    main()
