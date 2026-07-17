#!/usr/bin/env python3
"""Entry point for the eval suite: `run` a sweep, or `report` on past runs.

This module only does argument parsing and validation. The actual work
(running a matrix of model x harness x task combinations, or aggregating the
results log into a table) lives in runner.py and report.py, imported lazily
so this file works standalone before those modules exist.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from config import HARNESSES, ConfigError, load_models

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_MODELS_TOML = REPO_ROOT / "models.toml"
DEFAULT_RESULTS_PATH = REPO_ROOT / "results.csv"

DEFAULT_SPEED_PROMPT_SIZES = "128,512,2048"


def validate_choices(requested: list[str], valid: list[str], kind: str) -> str | None:
    """Check requested values against a valid set.

    Returns a human-readable error message (listing the valid choices) if
    anything requested is unknown, or None if everything checks out. Kept
    separate from argparse so it's directly unit-testable.
    """
    unknown = [v for v in requested if v not in valid]
    if not unknown:
        return None
    return (
        f"unknown {kind}: {', '.join(unknown)}\n"
        f"valid {kind} values are: {', '.join(sorted(valid))}"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cli.py",
        description="Run coding-agent evals across models, harnesses, and task-packs.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser(
        "run", help="Run a slice of the model x harness x task-pack matrix."
    )
    run_parser.add_argument(
        "--model",
        action="append",
        required=True,
        metavar="NAME",
        help="Model registry name from models.toml (repeatable).",
    )
    run_parser.add_argument(
        "--harness",
        action="append",
        required=True,
        metavar="NAME",
        choices=None,
        help=f"Harness to run against (repeatable). One of: {', '.join(sorted(HARNESSES))}.",
    )
    run_parser.add_argument(
        "--pack",
        required=True,
        metavar="ID",
        help="Task-pack id to run (e.g. coding-python).",
    )
    run_parser.add_argument(
        "--task",
        metavar="ID",
        help="Restrict to a single task within the pack (default: all tasks in the pack).",
    )
    run_parser.add_argument(
        "--reps",
        type=int,
        default=1,
        metavar="N",
        help="Repetitions per (model, harness, task) cell (default: 1).",
    )

    bench_parser = subparsers.add_parser(
        "bench",
        help="Run a direct-call benchmark (harness=direct, no workspace).",
    )
    bench_subparsers = bench_parser.add_subparsers(
        dest="bench_kind", required=True
    )

    speed_parser = bench_subparsers.add_parser(
        "speed", help="Prefill/decode tok/s and peak memory across prompt sizes."
    )
    speed_parser.add_argument(
        "--model",
        required=True,
        metavar="NAME",
        help="Model registry name from models.toml.",
    )
    speed_parser.add_argument(
        "--sizes",
        metavar="N,N,...",
        help=f"Comma-separated prompt sizes in words (default: {DEFAULT_SPEED_PROMPT_SIZES}).",
    )

    tool_parser = bench_subparsers.add_parser(
        "tool", help="Tool-call correctness bench (no execution)."
    )
    tool_parser.add_argument(
        "--model",
        required=True,
        metavar="NAME",
        help="Model registry name from models.toml.",
    )

    report_parser = subparsers.add_parser(
        "report", help="Print a comparison table from the results log."
    )
    report_parser.add_argument(
        "--pack", metavar="ID", help="Restrict the report to one task-pack id."
    )
    report_parser.add_argument(
        "--since", metavar="DATE", help="Only include runs on or after this ISO date."
    )
    report_parser.add_argument(
        "--until", metavar="DATE", help="Only include runs on or before this ISO date."
    )

    return parser


def cmd_run(args: argparse.Namespace) -> int:
    try:
        models = load_models(DEFAULT_MODELS_TOML)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    error = validate_choices(args.model, list(models), "model")
    if error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    error = validate_choices(args.harness, list(HARNESSES), "harness")
    if error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    try:
        import runner
    except ImportError:
        print(
            "error: runner not implemented yet (coming in a later unit)",
            file=sys.stderr,
        )
        return 1

    return runner.run(
        models=args.model,
        harnesses=args.harness,
        pack=args.pack,
        task=args.task,
        reps=args.reps,
    )


def cmd_bench(args: argparse.Namespace) -> int:
    try:
        models = load_models(DEFAULT_MODELS_TOML)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    error = validate_choices([args.model], list(models), "model")
    if error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    entry = models[args.model]

    if args.bench_kind == "speed":
        try:
            import benches.speed_bench as speed_bench
        except ImportError:
            print(
                "error: speed bench not implemented yet (coming in a later unit)",
                file=sys.stderr,
            )
            return 1

        kwargs = {}
        if args.sizes:
            try:
                kwargs["prompt_sizes"] = tuple(
                    int(s) for s in args.sizes.split(",")
                )
            except ValueError:
                print(
                    f"error: --sizes must be a comma-separated list of "
                    f"integers, got {args.sizes!r}",
                    file=sys.stderr,
                )
                return 1
        return speed_bench.run(entry, DEFAULT_RESULTS_PATH, **kwargs)

    try:
        import benches.tool_bench as tool_bench
    except ImportError:
        print(
            "error: tool bench not implemented yet (coming in a later unit)",
            file=sys.stderr,
        )
        return 1
    return tool_bench.run(entry, DEFAULT_RESULTS_PATH)


def cmd_report(args: argparse.Namespace) -> int:
    try:
        import report
    except ImportError:
        print(
            "error: report not implemented yet (coming in a later unit)",
            file=sys.stderr,
        )
        return 1

    return report.run(pack=args.pack, since=args.since, until=args.until)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        return cmd_run(args)
    if args.command == "bench":
        return cmd_bench(args)
    if args.command == "report":
        return cmd_report(args)

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
