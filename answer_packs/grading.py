"""Deterministic offline graders for answer-only benchmark packs."""

from __future__ import annotations

import re

from answer_packs.vendor.ifbench.instructions_registry import INSTRUCTION_DICT


def _instruction_check(instruction_id: str, kwargs: dict, response: str) -> bool:
    instruction_type = INSTRUCTION_DICT[instruction_id]
    instruction = instruction_type(instruction_id)
    args = {key: value for key, value in kwargs.items() if value is not None}
    instruction.build_description(**args)
    return bool(response and response.strip() and instruction.check_following(response))


def ifbench_grade(expected: dict, response: str) -> dict:
    """Match IFBench's pinned strict and loose response transformations."""
    strict = [
        _instruction_check(instruction_id, kwargs, response)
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
        if instruction_id == "format:sub-bullets":
            loose.append(_instruction_check(instruction_id, kwargs, response))
            continue
        loose.append(any(
            bool(candidate.strip()) and _instruction_check(
                instruction_id, kwargs, candidate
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
    first_start = re.search(r"([A-Za-z]+),[ \t]*([0-9]{1,2}:[0-9]{2})(?![0-9:])", response)
    if not first_start:
        return "", -1, -1
    day, start = first_start.groups()
    after_start = response[first_start.end():]
    suffix = r"[ \t]*(?:a\.?m\.?|p\.?m\.?)(?![A-Za-z])"
    if re.match(suffix, after_start, re.IGNORECASE):
        return "", -1, -1
    interval = re.match(r"[ \t]*[-–][ \t]*([0-9]{1,2}:[0-9]{2})(?![0-9:])", after_start)
    if not interval:
        return "", -1, -1
    end = interval.group(1)
    if re.match(suffix, after_start[interval.end():], re.IGNORECASE):
        return "", -1, -1
    return day.strip(), _minutes_after_midnight(start), _minutes_after_midnight(end)


def _minutes_after_midnight(value: str) -> int:
    hour, minute = value.split(":", 1)
    return int(hour) * 60 + int(minute)


def natural_plan_grade(expected: dict, response: str) -> bool:
    return natural_plan_parse(response) == natural_plan_parse(expected["golden_plan"])
