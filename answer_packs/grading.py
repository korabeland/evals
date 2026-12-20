"""Deterministic offline graders for answer-only benchmark packs."""

from __future__ import annotations

import copy
import re

from answer_packs.vendor.ifbench.instructions_registry import INSTRUCTION_DICT


def _instruction_check(instruction_id: str, kwargs: dict, response: str) -> bool:
    instruction_type = INSTRUCTION_DICT[instruction_id]
    instruction = instruction_type(instruction_id)
    args = {key: value for key, value in kwargs.items() if value is not None}
    instruction.build_description(**args)
    return bool(response and response.strip() and instruction.check_following(response))


def ifbench_grade(case: dict, expected: dict, response: str) -> dict:
    """Match IFBench's pinned strict and loose response transformations."""
    strict = [
        _instruction_check(instruction_id, copy.deepcopy(kwargs), response)
        for instruction_id, kwargs in zip(expected["instruction_id_list"], expected["kwargs"])
    ]
    lines = response.split("\n")
    variants = [
        response,
        response.replace("*", ""),
        "\n".join(lines[1:]).strip(),
        "\n".join(lines[:-1]).strip(),
        "\n".join(lines[1:-1]).strip(),
        "\n".join(lines[1:]).strip().replace("*", ""),
        "\n".join(lines[:-1]).strip().replace("*", ""),
        "\n".join(lines[1:-1]).strip().replace("*", ""),
    ]
    loose = []
    for instruction_id, kwargs in zip(expected["instruction_id_list"], expected["kwargs"]):
        loose.append(any(
            bool(candidate.strip()) and _instruction_check(
                instruction_id, copy.deepcopy(kwargs), candidate
            )
            for candidate in variants
        ))
    return {
        "strict_constraints": strict,
        "strict_prompt_pass": all(strict),
        "loose_constraints": loose,
        "loose_prompt_pass": all(loose),
    }


def natural_plan_parse(response: str) -> tuple[str, int, int]:
    """Port of Natural Plan's exact calendar response parser at the pinned revision."""
    matches = re.findall(r"[A-Za-z]+,\s*[0-9]+:[0-9]+\s*[-–]\s*[0-9]+:[0-9]+", response)
    if not matches:
        return "", -1, -1
    day, hours = matches[0].split(",", 1)
    start, end = (part.strip() for part in re.split(r"[-–]", hours, maxsplit=1))
    return day.strip(), _minutes_after_midnight(start), _minutes_after_midnight(end)


def _minutes_after_midnight(value: str) -> int:
    hour, minute = value.split(":", 1)
    return int(hour) * 60 + int(minute)


def natural_plan_grade(expected: dict, response: str) -> bool:
    return natural_plan_parse(response) == natural_plan_parse(expected["golden_plan"])
