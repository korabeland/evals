"""Grader for the implement_function task.

Loads <workspace>/wordcount.py as a module and exercises top_words against a
handful of hand-computed cases, including the two spec-adherence probes the
task exists to catch: a tie-break case (ties -> alphabetical) and an
n > distinct-words case (return all, no padding).

Usage: python3 grade.py <workspace_dir>

Prints exactly one JSON verdict line to stdout and exits 0 in every graded
case. A nonzero exit means this script itself crashed, which the grading
engine treats as an infra error (grader_crash), not a model failure.
"""

import contextlib
import importlib.util
import json
import sys
from pathlib import Path


def _verdict(status: str, failure_reason: str = "") -> dict:
    return {"status": status, "failure_reason": failure_reason}


def _load_module(module_path: Path):
    spec = importlib.util.spec_from_file_location("wordcount", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # may raise on syntax errors / exceptions
    return module


def main() -> None:
    workspace_dir = Path(sys.argv[1])
    module_path = workspace_dir / "wordcount.py"

    if not module_path.is_file():
        print(json.dumps(_verdict("fail", "no_artifact")))
        return

    # Model code runs in-process here: redirect its stdout to stderr so a
    # stray print() can't pollute the verdict line, and catch BaseException
    # so a sys.exit()/KeyboardInterrupt from model code grades as a crash
    # instead of killing this grader (which would look like an infra error).
    try:
        with contextlib.redirect_stdout(sys.stderr):
            module = _load_module(module_path)
            top_words = module.top_words
    except BaseException:
        print(json.dumps(_verdict("fail", "crash")))
        return

    cases = [
        ("v2 123 v2 007", 10, [("v2", 2), ("007", 1), ("123", 1)]),
        ("' ' a", 3, [("'", 2), ("a", 1)]),
        ("apple apple banana", 0, []),
        # (text, n, expected)
        ("apple banana apple cherry banana apple", 2,
         [("apple", 3), ("banana", 2)]),
        # tie-break probe: cat/dog/bird all count 2 -> alphabetical order.
        ("cat dog bird cat dog bird", 2,
         [("bird", 2), ("cat", 2)]),
        # n > distinct-words probe: only 3 distinct words exist, no padding.
        ("one two three", 10,
         [("one", 1), ("three", 1), ("two", 1)]),
        # empty text -> empty list.
        ("", 5, []),
        # case-insensitivity.
        ("Apple apple APPLE", 3, [("apple", 3)]),
        # apostrophes stay inside a word; punctuation is a pure separator.
        ("don't, don't stop!", 5, [("don't", 2), ("stop", 1)]),
    ]

    try:
        with contextlib.redirect_stdout(sys.stderr):
            for text, n, expected in cases:
                result = top_words(text, n)
                assert result == expected, (
                    f"top_words({text!r}, {n}) = {result!r}, expected {expected!r}"
                )
    except Exception:
        print(json.dumps(_verdict("fail", "wrong_answer")))
        return
    except BaseException:
        # SystemExit/KeyboardInterrupt raised by model code mid-call.
        print(json.dumps(_verdict("fail", "crash")))
        return

    print(json.dumps(_verdict("pass")))


if __name__ == "__main__":
    main()
