"""Offline proof checks for the two fixed direct-answer packs."""

import json
import collections
import csv
from pathlib import Path

from answer_packs.grading import ifbench_grade, natural_plan_grade
from answer_packs import runner
from answer_packs.vendor.ifbench.instructions_registry import INSTRUCTION_DICT
import config

ROOT = Path(__file__).resolve().parents[1]


def _rows(pack: str) -> tuple[list[dict], dict[str, dict]]:
    path = ROOT / "tasks" / pack / "data"
    cases = [json.loads(line) for line in (path / "cases.jsonl").read_text().splitlines()]
    answers = [json.loads(line) for line in (path / "answers.jsonl").read_text().splitlines()]
    return cases, {row["id"]: row for row in answers}


def test_ifbench_sample_loads_and_grades_perfect_and_wrong_responses():
    cases, answers = _rows("ifbench")
    assert len(cases) == len(answers) == 100
    case = next(row for row in cases if row["id"] == "ifbench-017")
    expected = answers[case["id"]]
    perfect = "There are 2 items and 4 parts."
    result = ifbench_grade(case, expected, perfect)
    assert result["strict_prompt_pass"] is True
    assert result["strict_constraints"] == [True]
    wrong = "There are several items and parts."
    assert ifbench_grade(case, expected, wrong)["strict_prompt_pass"] is False


def test_removing_each_required_ifbench_constraint_reduces_score():
    cases, answers = _rows("ifbench")
    case = {"id": "ablation-proof", "prompt": "Meet both constraints."}
    expected = {
        "instruction_id_list": ["count:numbers", "sentence:keyword"],
        "kwargs": [{"N": 2}, {"N": 8, "word": "beacon"}],
    }
    perfect = "2 ideas. 4 pieces. First line. Second line. Third line. Fourth line. Fifth line. Beacon rises."
    assert ifbench_grade(case, expected, perfect)["strict_prompt_pass"]
    without_number_constraint = perfect.replace("2 ideas", "Two ideas")
    without_keyword_constraint = perfect.replace("Beacon", "Signal")
    assert sum(ifbench_grade(case, expected, without_number_constraint)["strict_constraints"]) == 1
    assert sum(ifbench_grade(case, expected, without_keyword_constraint)["strict_constraints"]) == 1


def test_sub_bullet_removal_fails_strict_and_loose_on_sampled_counterexamples():
    cases, answers = _rows("ifbench")
    for case_id in ("ifbench-127", "ifbench-128", "ifbench-135"):
        case = next(row for row in cases if row["id"] == case_id)
        expected = answers[case_id]
        valid = "* Analysis\n- evidence\n* Findings\n- patterns and data"
        if case_id == "ifbench-135":
            valid += " trends results systems measures changes reports methods models"
        baseline = ifbench_grade(case, expected, valid)
        assert baseline["strict_constraints"][0] is True, case_id
        assert baseline["loose_constraints"][0] is True, case_id
        removed = ifbench_grade(case, expected, valid.replace("*", ""))
        assert removed["strict_constraints"][0] is False, case_id
        assert removed["loose_constraints"][0] is False, case_id


def test_natural_plan_sample_loads_and_grades_perfect_wrong_and_time_spellings():
    cases, answers = _rows("natural_plan_calendar_scheduling")
    assert len(cases) == len(answers) == 100
    case = cases[0]
    expected = answers[case["id"]]
    golden = expected["golden_plan"]
    assert natural_plan_grade(expected, golden)
    assert natural_plan_grade({"golden_plan": "Monday, 09:00 - 10:00"}, "Monday, 9:00 - 10:00")
    assert natural_plan_grade({"golden_plan": "Monday, 09:00 - 10:00"}, "Monday,  09:00   -   10:00  ")
    assert natural_plan_grade({"golden_plan": "Monday, 09:00 - 10:00"}, "Monday, 09:00 – 10:00")
    assert not natural_plan_grade({"golden_plan": "Monday, 13:00 - 14:00"}, "Monday, 13:15 - 14:00")
    assert not natural_plan_grade({"golden_plan": "Monday, 09:00 - 10:00"}, "Monday, 9:00 - 23:30")
    assert collections.Counter(case["stratum"] for case in cases) == {
        "num_days=1": 50,
        "num_days=5": 50,
    }
    assert all(answers[case["id"]]["golden_plan"] not in case["prompt"] for case in cases)


def test_every_sampled_ifbench_constraint_has_a_pinned_verifier():
    _, answers = _rows("ifbench")
    identifiers = {
        instruction_id
        for expected in answers.values()
        for instruction_id in expected["instruction_id_list"]
    }
    assert identifiers <= INSTRUCTION_DICT.keys()


def test_ifbench_grading_is_repeatable_for_the_fixed_sample():
    cases, answers = _rows("ifbench")
    for case in cases:
        expected = answers[case["id"]]
        first = ifbench_grade(case, expected, "A fixed response with a stable shape.")
        second = ifbench_grade(case, expected, "A fixed response with a stable shape.")
        assert first == second, case["id"]


def test_direct_adapter_sends_only_the_prompt_to_local_ollama(monkeypatch):
    calls = []

    def fake_post(url, payload, timeout):
        calls.append((url, payload, timeout))
        return {"message": {"content": "answer"}, "prompt_eval_count": 2, "eval_count": 1}

    monkeypatch.setattr(runner.ollamaapi, "post_json", fake_post)
    entry = config.ModelEntry(name="local-test", tag="fixture", backend="local",
                              upstream="http://remote.invalid:9999")
    response, elapsed, prompt_tokens, completion_tokens = runner._response(entry, "Only this prompt.")
    assert response == "answer"
    assert calls[0][0] == "http://127.0.0.1:11434/api/chat"
    assert calls[0][1]["messages"] == [{"role": "user", "content": "Only this prompt."}]
    assert calls[0][1]["options"] == {"temperature": 0}
    assert prompt_tokens == 2 and completion_tokens == 1


def test_direct_pack_runs_write_distinct_pack_identity_rows(monkeypatch, tmp_path):
    entry = config.ModelEntry(name="local-test", tag="fixture", backend="local")
    monkeypatch.setattr(runner.config, "load_models", lambda _: {"local-test": entry})
    monkeypatch.setattr(runner, "_response", lambda _entry, _prompt: ("stub", 0.1, 3, 2))
    monkeypatch.setattr(runner, "grade", lambda pack, *_: (
        {"strict_constraints": [True], "strict_prompt_pass": True,
         "loose_constraints": [True], "loose_prompt_pass": True}
        if pack == "ifbench" else True
    ))
    for pack, expected_id in [
        ("ifbench", "ifbench"),
        ("natural-plan", "natural-plan-calendar-scheduling"),
    ]:
        output = tmp_path / f"{pack}.csv"
        monkeypatch.setattr(runner, "ROOT", tmp_path)
        monkeypatch.setattr(runner, "_jsonl", lambda path: (
            [{"id": "stub", "prompt": "stub"}] if path.name == "cases.jsonl"
            else [{"id": "stub", "instruction_id_list": ["fake"], "kwargs": [{}], "golden_plan": "Monday, 9:00 - 10:00"}]
        ))
        assert runner.run("local-test", pack) == 0
        output = tmp_path / f"results-{pack}.csv"
        with output.open(newline="", encoding="utf-8") as handle:
            row = next(csv.DictReader(handle))
        assert row["task_pack"] == expected_id
        assert row["task_pack_version"] == "1"
