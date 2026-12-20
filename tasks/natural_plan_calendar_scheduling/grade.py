"""Offline exact grader for Natural Plan calendar scheduling."""

from answer_packs.grading import natural_plan_grade


def grade(case: dict, expected: dict, response: str) -> bool:
    return natural_plan_grade(expected, response)
