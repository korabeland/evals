#!/usr/bin/env python3
"""Command-line dispatch for the eval suite.

Validation of model/harness/pack names for `run` lives in runner.run;
`bench` validates its own --model here
via validate_choices (it loads the registry itself and never goes through
runner).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import report
import publish_results
import ratings
import recheck
import resultslog
import runner
import settings
import setup_check
import viewer
from answer_packs import PACKS as ANSWER_PACKS
from benches import classify_bench, speed_bench, tool_bench
from config import HARNESSES, ConfigError, load_effective_models

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_MODELS_TOML = REPO_ROOT / "models.toml"
OWN_RESULTS = "results_file in your settings, or my-results.csv"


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


def positive_seconds(value: str) -> int:
    try:
        seconds = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a positive integer number of seconds") from None
    if seconds <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer number of seconds")
    return seconds


def _results_path(args: argparse.Namespace) -> Path:
    if args.results is None:
        return settings.resolve_results_path(resultslog.DEFAULT_PATH)
    path = Path(args.results)
    return path if path.is_absolute() else REPO_ROOT / path


def _run_results_path(args: argparse.Namespace) -> Path:
    """`run` writes to settings results_file or the default results file unless overridden."""
    if args.results is not None:
        return _results_path(args)
    return settings.resolve_results_path(resultslog.DEFAULT_PATH)


def _add_results_argument(parser: argparse.ArgumentParser, help_text: str) -> None:
    parser.add_argument("--results", default=None,
                        metavar="PATH", help=help_text)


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
        help="Model name from models.toml or your settings file (repeatable).",
    )
    run_parser.add_argument(
        "--harness",
        action="append",
        required=True,
        metavar="NAME",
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
    run_parser.add_argument("--results", default=None, metavar="PATH",
                            help=f"Results CSV (default: {OWN_RESULTS}). "
                                 "Aided runs save beside it, in a file whose name starts with aid-.")
    run_parser.add_argument("--aid", metavar="NAME",
                            help="Pi only: give the agent one fixed aid from aids/ "
                                 "(page-check is limited to playground-build-v4). "
                                 "Logged in the condition column.")

    run_parser.add_argument("--long-time-pass", action="store_true",
                            help="Run only ladder T1 tasks with a separate agent limit (default: 600 seconds).")
    run_parser.add_argument("--long-time-limit", type=positive_seconds, metavar="SECONDS",
                            help="Agent limit for --long-time-pass; positive integer seconds (default: 600).")
    run_parser.add_argument("--mini-request-timeout-s", type=positive_seconds,
                            metavar="SECONDS", help="Per-request timeout for mini-swe-agent (default: 120).")
    run_parser.add_argument("--mini-failfast-after-cancel", action="store_true",
                            help="End a mini-swe-agent attempt promptly once the proxy fences a cancelled generation.")
    run_parser.add_argument("--t1-agent-timeout-s", type=positive_seconds,
                            metavar="SECONDS", help="Override the agent execution deadline for ladder T1 tasks.")
    run_parser.add_argument("--t2-agent-timeout-s", type=positive_seconds,
                            metavar="SECONDS", help="Override the agent execution deadline for ladder T2 tasks.")
    run_parser.add_argument("--thinking", choices=["on", "off"],
                            help="Override model thinking for this invocation, if supported.")
    run_parser.add_argument("--keep-passing-workspaces", action="store_true",
                            help="Keep passing task workspaces for later judge benchmarks (uses extra disk).")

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
    _add_results_argument(speed_parser, f"Results CSV (default: {OWN_RESULTS}).")
    speed_parser.add_argument(
        "--model",
        required=True,
        metavar="NAME",
        help="Model name from models.toml or your settings file.",
    )
    speed_parser.add_argument(
        "--sizes",
        metavar="N,N,...",
        help="Comma-separated prompt sizes in words (default: "
        + ",".join(str(n) for n in speed_bench.DEFAULT_PROMPT_SIZES) + ").",
    )

    tool_parser = bench_subparsers.add_parser(
        "tool", help="Tool-call correctness bench (no execution)."
    )
    _add_results_argument(tool_parser, f"Results CSV (default: {OWN_RESULTS}).")
    tool_parser.add_argument(
        "--model",
        required=True,
        metavar="NAME",
        help="Model name from models.toml or your settings file.",
    )

    classify_parser = bench_subparsers.add_parser(
        "classify", help="Router replay or judge agreement benchmark."
    )
    _add_results_argument(classify_parser, f"Results CSV (default: {OWN_RESULTS}).")
    classify_parser.add_argument("--model", required=True, metavar="NAME",
                                 help="Model name from models.toml or your settings file.")
    classify_parser.add_argument("--mode", required=True, choices=["router", "judge"],
                                 help="Evaluate model routing or pass/fail judging.")

    answer_parser = subparsers.add_parser(
        "answer-pack", help="Run a local model directly on an answer-only benchmark pack."
    )
    answer_parser.add_argument("--model", required=True, metavar="NAME",
                               help="Local Ollama model registry name.")
    answer_parser.add_argument("--pack", required=True, choices=ANSWER_PACKS,
                               help="Answer pack to run.")
    answer_parser.add_argument("--thinking", metavar="LEVEL",
                               help="Thinking level for this run: off, on, or a level the model "
                                    "lists, such as low or high. Default: the model entry's "
                                    "setting, if it has one.")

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
    report_parser.add_argument(
        "--format",
        choices=["table", "json"],
        default="table",
        help="Output format: fixed-width table (default) or machine-readable JSON.",
    )
    _add_results_argument(report_parser, f"Results CSV to read (default: {OWN_RESULTS}).")
    report_parser.add_argument(
        "--ratings", default="ratings.csv", metavar="PATH",
        help="Ratings CSV to show beside pass rates (default: ratings.csv; missing files show zero ratings).",
    )

    view_parser = subparsers.add_parser(
        "view", help="Write the results scorecard page and open it in the browser."
    )
    _add_results_argument(view_parser, "Show only this results CSV as your results "
                                       "(default: every results file on this computer).")
    view_parser.add_argument("--out", default="artifacts/scorecard.html", metavar="PATH",
                             help="Page to write (default: artifacts/scorecard.html).")
    view_parser.add_argument("--no-open", action="store_true",
                             help="Write the page without opening a browser.")

    ratings_parser = subparsers.add_parser(
        "convert-ratings",
        help="Write a ratings CSV from saved JSON scores (never overwrites a file).",
    )
    ratings_parser.add_argument("--ratings-json", required=True, metavar="PATH")
    ratings_parser.add_argument("--page-map", required=True, metavar="PATH",
                                help="JSON list mapping each page id to run_id, model_tag, harness, task and repetition_index.")
    ratings_parser.add_argument("--pages-dir", required=True, metavar="DIR",
                                help="Folder holding one subfolder of page files per page id.")
    ratings_parser.add_argument("--out", default="ratings.csv", metavar="PATH")
    ratings_parser.add_argument("--rater", default="reviewer", metavar="NAME",
                                help="Name to record as the rater (default: reviewer).")
    ratings_parser.add_argument("--date", default=None, metavar="YYYY-MM-DD",
                                help="Rating date to record (default: today).")

    publish_parser = subparsers.add_parser(
        "publish-results", help="Commit and push results to main."
    )
    publish_parser.add_argument("--results", default="results.csv", metavar="PATH",
                                help="Repository results CSV to publish (default: results.csv).")

    recheck_parser = subparsers.add_parser(
        "recheck",
        help="Re-run the current grader on kept workspaces and correct stale rows.",
    )
    recheck_parser.add_argument("--pack", required=True, help="Task pack id, e.g. playground-build-v4.")
    recheck_parser.add_argument("--reason", default="grader_timeout",
                                help="failure_reason to re-check (default: grader_timeout).")
    recheck_parser.add_argument("--dry-run", action="store_true",
                                help="Print what would change; write nothing.")
    _add_results_argument(recheck_parser, f"Results CSV to correct (default: {OWN_RESULTS}).")

    check_parser = subparsers.add_parser(
        "check",
        help="Check Python, Ollama, model, agent, test tool, and browser readiness.",
    )
    check_parser.add_argument(
        "--model",
        default=None,
        metavar="NAME",
        help=f"Model registry name to check (default: {setup_check.DEFAULT_MODEL}).",
    )
    check_parser.add_argument(
        "--harness",
        default=setup_check.DEFAULT_HARNESS,
        metavar="NAME",
        help=f"Agent harness to check (default: {setup_check.DEFAULT_HARNESS}).",
    )
    check_parser.add_argument(
        "--pack",
        default=None,
        metavar="ID",
        help="Task-pack id (marks test tool or browser required when that pack uses it).",
    )

    return parser


def cmd_run(args: argparse.Namespace) -> int:
    if args.aid and args.results is not None:
        print(
            "error: --results cannot be used with --aid; "
            "aided runs always write to their own file",
            file=sys.stderr,
        )
        return 1
    return runner.run(
        models=args.model,
        harnesses=args.harness,
        pack=args.pack,
        task=args.task,
        reps=args.reps,
        long_time_pass=args.long_time_pass,
        long_time_limit=args.long_time_limit,
        mini_request_timeout_s=args.mini_request_timeout_s,
        mini_failfast_after_cancel=args.mini_failfast_after_cancel,
        t1_agent_timeout_s=args.t1_agent_timeout_s,
        t2_agent_timeout_s=args.t2_agent_timeout_s,
        thinking_override=args.thinking,
        keep_passing_workspaces=args.keep_passing_workspaces,
        aid=args.aid,
        results_path=None if args.aid else _run_results_path(args),
    )


def cmd_bench(args: argparse.Namespace) -> int:
    try:
        models = load_effective_models(DEFAULT_MODELS_TOML, settings.load_settings().models)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    error = validate_choices([args.model], list(models), "model")
    if error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    entry = models[args.model]

    if args.bench_kind == "speed":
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
        return speed_bench.run(entry, _results_path(args), **kwargs)

    if args.bench_kind == "classify":
        return classify_bench.run(entry, _results_path(args), args.mode)

    return tool_bench.run(entry, _results_path(args))


def cmd_report(args: argparse.Namespace) -> int:
    ratings_path = Path(args.ratings)
    if not ratings_path.is_absolute():
        ratings_path = REPO_ROOT / ratings_path
    return report.run(
        pack=args.pack, since=args.since, until=args.until, fmt=args.format,
        path=_results_path(args), ratings_path=ratings_path,
    )


def cmd_view(args: argparse.Namespace) -> int:
    try:
        results_file = _results_path(args)
        named = args.results is not None or settings.load_settings().results_file is not None
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.results is not None and not results_file.is_file():
        print(f"error: no results file at {results_file}", file=sys.stderr)
        return 1
    out = Path(args.out)
    return viewer.write(
        REPO_ROOT, results_file, out if out.is_absolute() else REPO_ROOT / out,
        all_mine=named, only=args.results is not None, show=not args.no_open,
    )


def cmd_convert_ratings(args: argparse.Namespace) -> int:
    out = Path(args.out)
    if not out.is_absolute():
        out = REPO_ROOT / out
    try:
        count = ratings.convert_json(
            args.ratings_json, args.page_map, args.pages_dir, out, rater=args.rater, rated_on=args.date
        )
    except (FileExistsError, ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"wrote {count} ratings to {out}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    try:
        results = setup_check.run_checks(
            models_toml=DEFAULT_MODELS_TOML,
            model_name=args.model,
            harness_name=args.harness,
            pack_id=args.pack,
            upstream=runner.PROXY_UPSTREAM,
            tasks_dir=runner.TASKS_DIR,
        )
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(setup_check.format_checks(results))
    return 0 if all(r.ok for r in results if r.required) else 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "check":
        return cmd_check(args)
    if args.command == "publish-results":
        return publish_results.publish(REPO_ROOT, args.results)
    if args.command == "recheck":
        return recheck.recheck(_results_path(args), args.pack, reason=args.reason, dry_run=args.dry_run)
    if args.command == "view":
        return cmd_view(args)
    if args.command == "convert-ratings":
        return cmd_convert_ratings(args)
    if args.command == "run":
        return cmd_run(args)
    if args.command == "bench":
        return cmd_bench(args)
    if args.command == "answer-pack":
        from answer_packs import runner as answer_runner
        return answer_runner.run(args.model, args.pack, args.thinking)
    return cmd_report(args)


if __name__ == "__main__":
    sys.exit(main())
