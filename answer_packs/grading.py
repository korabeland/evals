"""Deterministic offline graders for answer-only benchmark packs."""

from __future__ import annotations

import copy
import random
import re

from answer_packs.vendor.ifbench.instructions_registry import INSTRUCTION_DICT


def _instruction_check(instruction_id: str, kwargs: dict, prompt: str, response: str) -> bool:
    instruction_type = INSTRUCTION_DICT[instruction_id]
    instruction = instruction_type(instruction_id)
    args = {key: value for key, value in kwargs.items() if value is not None}
    random_state = random.getstate()
    try:
        random.seed("ifbench-pack-v1")
        instruction.build_description(**args)
        instruction_args = instruction.get_instruction_args()
        if instruction_args and "prompt" in instruction_args:
            instruction.build_description(prompt=prompt)
        return bool(response and response.strip() and instruction.check_following(response))
    finally:
        random.setstate(random_state)


def ifbench_grade(case: dict, expected: dict, response: str) -> dict:
    """Match IFBench's pinned strict and loose response transformations."""
    strict = [
        _instruction_check(instruction_id, copy.deepcopy(kwargs), case["prompt"], response)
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
                instruction_id, copy.deepcopy(kwargs), case["prompt"], candidate
            )
            for candidate in variants
        ))
    return {
        "strict_constraints": strict,
        "strict_prompt_pass": all(strict),
        "loose_constraints": loose,
        "loose_prompt_pass": all(loose),
    }


def natural_plan_parse(response: str) -> tuple[str, float, float]:
    """Port of Natural Plan's exact calendar response parser at the pinned revision."""
    matches = re.findall(r"[A-Za-z]+, [0-9]+:[0-9]+ - [0-9]+:[0-9]+", response)
    if not matches:
        return "", -1, -1
    day, hours = matches[0].split(",", 1)
    start, end = (part.strip() for part in hours.split("-", 1))
    return day.strip(), _hour_to_num(start), _hour_to_num(end)


def _hour_to_num(value: str) -> float:
    hour, minute = value.split(":", 1)
    return float(hour) + (0.5 if minute == "30" else 0.0)


def natural_plan_grade(expected: dict, response: str) -> bool:
    return natural_plan_parse(response) == natural_plan_parse(expected["golden_plan"])
