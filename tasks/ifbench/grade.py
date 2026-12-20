"""Offline IFBench adapter over the pinned local verifier registry."""

from answer_packs.grading import ifbench_grade


def grade(case: dict, expected: dict, response: str) -> dict:
    return ifbench_grade(case, expected, response)
