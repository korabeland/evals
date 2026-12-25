"""Tests for report.py: the F2 comparison table over the results log."""

from __future__ import annotations

import csv
import io
import json
import pytest

import cli
import resultslog
import report

_run_counter = 0


def _row(**overrides) -> dict:
    """A minimal-but-plausible local pass row, overridable per test."""
    global _run_counter
    _run_counter += 1
    base = {
        "run_id": f"run-{_run_counter}",
        "timestamp": "2026-07-17T00:00:00Z",
        "model_tag": "model-a",
        "backend_type": "local",
        "backend_name": "ollama-local",
        "harness": "pi",
        "task_pack": "coding-python",
        "task": "create_file",
        "repetition_index": 0,
        "status": "pass",
        "decode_tokens_per_sec": 50.0,
        "peak_memory_mb": 4096,
    }
    base.update(overrides)
    return base


def _run_report(log_path, **kwargs) -> str:
    out = io.StringIO()
    exit_code = report.run(path=str(log_path), out=out, **kwargs)
    assert exit_code == 0
    return out.getvalue()


def test_four_cells_correct_fractions_and_f2_ordering(tmp_path):
    log_path = tmp_path / "results.csv"

    # model-a / pi: 2/2 pass, mean tok/s 50 -> ranks first (100%, higher tok/s)
    resultslog.append(
        log_path,
        _row(
            model_tag="model-a", harness="pi", status="pass", decode_tokens_per_sec=55.0
        ),
    )
    resultslog.append(
        log_path,
        _row(
            model_tag="model-a", harness="pi", status="pass", decode_tokens_per_sec=45.0
        ),
    )

    # model-b / pi: 2/2 pass, mean tok/s 40 -> ties on pass rate, loses tiebreak
    resultslog.append(
        log_path,
        _row(
            model_tag="model-b", harness="pi", status="pass", decode_tokens_per_sec=42.0
        ),
    )
    resultslog.append(
        log_path,
        _row(
            model_tag="model-b", harness="pi", status="pass", decode_tokens_per_sec=38.0
        ),
    )

    # model-a / qwen: 1/2 pass -> 50%
    resultslog.append(
        log_path, _row(model_tag="model-a", harness="qwen", status="pass")
    )
    resultslog.append(
        log_path,
        _row(
            model_tag="model-a",
            harness="qwen",
            status="fail",
            failure_reason="wrong_answer",
        ),
    )

    # model-b / qwen: 0/2 pass -> 0%
    resultslog.append(
        log_path,
        _row(
            model_tag="model-b",
            harness="qwen",
            status="fail",
            failure_reason="wrong_answer",
        ),
    )
    resultslog.append(
        log_path,
        _row(
            model_tag="model-b",
            harness="qwen",
            status="fail",
            failure_reason="wrong_answer",
        ),
    )

    output = _run_report(log_path)
    lines = [line for line in output.splitlines() if line.strip()]

    def line_index(model_tag, harness):
        for i, line in enumerate(lines):
            if line.startswith(f"{model_tag:<22} {harness:<10}"):
                return i
        raise AssertionError(f"no line for {model_tag}/{harness} in:\n{output}")

    i_a_pi = line_index("model-a", "pi")
    i_b_pi = line_index("model-b", "pi")
    i_a_qwen = line_index("model-a", "qwen")
    i_b_qwen = line_index("model-b", "qwen")

    assert i_a_pi < i_b_pi < i_a_qwen < i_b_qwen
    assert "2/2 (100%)" in lines[i_a_pi]
    assert "2/2 (100%)" in lines[i_b_pi]
    assert "1/2 (50%)" in lines[i_a_qwen]
    assert "0/2 (0%)" in lines[i_b_qwen]


def test_playground_task_ids_aggregate_as_one_pack(tmp_path):
    log_path = tmp_path / "results.csv"
    task_ids = [
        "t1_expense_ledger",
        "t2_csv_reconcile",
        "t3_dependency_order",
        "t4_work_queue",
        "t5_access_log",
        "t6_tree_manifest",
    ]
    for index, task_id in enumerate(task_ids):
        resultslog.append(
            log_path,
            _row(
                task_pack="playground-build",
                task_pack_version="1",
                task=task_id,
                status="pass" if index < 4 else "fail",
            ),
        )

    payload = json.loads(_run_report(log_path, fmt="json"))
    assert len(payload["cells"]) == 1
    assert payload["cells"][0]["tier"] == "bench"
    assert payload["cells"][0]["passes"] == 4
    assert payload["cells"][0]["valid_runs"] == 6


def test_ae2_local_and_cloud_cells_blank_where_na(tmp_path):
    log_path = tmp_path / "results.csv"

    resultslog.append(
        log_path,
        _row(
            model_tag="local-model",
            harness="pi",
            backend_type="local",
            decode_tokens_per_sec=60.0,
            peak_memory_mb=8192,
            cost_usd=None,
        ),
    )
    resultslog.append(
        log_path,
        _row(
            model_tag="cloud-model",
            harness="goose",
            backend_type="cloud",
            decode_tokens_per_sec=30.0,
            peak_memory_mb=None,  # cloud: no local memory reading
            cost_usd=None,  # subscription-flat: no per-run cost
        ),
    )

    output = _run_report(log_path)
    lines = [line for line in output.splitlines() if line.strip()]

    local_line = next(line for line in lines if line.startswith("local-model"))
    cloud_line = next(line for line in lines if line.startswith("cloud-model"))

    assert "local" in local_line.split()  # local marker present
    assert "8192" in local_line
    assert "60.0" in local_line

    assert "30.0" in cloud_line  # tok/s still reported for cloud
    # memory and cost columns are blank for the cloud row: no stray "None"
    assert "None" not in cloud_line


def test_ae3_three_weeks_one_view_since_excludes_oldest(tmp_path):
    log_path = tmp_path / "results.csv"

    resultslog.append(
        log_path, _row(model_tag="week1-model", timestamp="2026-06-01T00:00:00Z")
    )
    resultslog.append(
        log_path, _row(model_tag="week2-model", timestamp="2026-06-10T00:00:00Z")
    )
    resultslog.append(
        log_path, _row(model_tag="week3-model", timestamp="2026-07-01T00:00:00Z")
    )

    all_output = _run_report(log_path)
    assert "week1-model" in all_output
    assert "week2-model" in all_output
    assert "week3-model" in all_output

    filtered_output = _run_report(log_path, since="2026-06-05")
    assert "week1-model" not in filtered_output
    assert "week2-model" in filtered_output
    assert "week3-model" in filtered_output


def test_until_excludes_newest(tmp_path):
    log_path = tmp_path / "results.csv"

    resultslog.append(
        log_path, _row(model_tag="week1-model", timestamp="2026-06-01T00:00:00Z")
    )
    resultslog.append(
        log_path, _row(model_tag="week2-model", timestamp="2026-06-10T00:00:00Z")
    )
    resultslog.append(
        log_path, _row(model_tag="week3-model", timestamp="2026-07-01T00:00:00Z")
    )

    filtered_output = _run_report(log_path, until="2026-06-15")
    assert "week1-model" in filtered_output
    assert "week2-model" in filtered_output
    assert "week3-model" not in filtered_output

    # until is inclusive: a run ON the boundary date stays in.
    boundary_output = _run_report(log_path, until="2026-06-10")
    assert "week2-model" in boundary_output
    assert "week3-model" not in boundary_output


def test_since_and_until_combined_keep_only_the_window(tmp_path):
    log_path = tmp_path / "results.csv"

    resultslog.append(
        log_path, _row(model_tag="week1-model", timestamp="2026-06-01T00:00:00Z")
    )
    resultslog.append(
        log_path, _row(model_tag="week2-model", timestamp="2026-06-10T00:00:00Z")
    )
    resultslog.append(
        log_path, _row(model_tag="week3-model", timestamp="2026-07-01T00:00:00Z")
    )

    windowed = _run_report(log_path, since="2026-06-05", until="2026-06-15")
    assert "week1-model" not in windowed
    assert "week2-model" in windowed
    assert "week3-model" not in windowed


def test_error_rows_excluded_from_denominator_and_surfaced_in_notice(tmp_path):
    log_path = tmp_path / "results.csv"

    resultslog.append(log_path, _row(model_tag="model-a", harness="pi", status="pass"))
    resultslog.append(
        log_path,
        _row(model_tag="model-a", harness="pi", status="error", task="edit_code"),
    )

    output = _run_report(log_path)

    assert "1/1 (100%)" in output
    assert "1 error rows excluded (infra-invalid) -- re-run:" in output
    assert "model-a" in output and "pi" in output


def test_repetitions_aggregate_never_binary(tmp_path):
    log_path = tmp_path / "results.csv"

    for i, status in enumerate(["pass", "pass", "pass", "fail", "fail"]):
        resultslog.append(
            log_path,
            _row(model_tag="model-a", harness="pi", repetition_index=i, status=status),
        )

    output = _run_report(log_path)
    assert "3/5 (60%)" in output


def test_close_call_notice_satisfied_after_five_reps(tmp_path):
    log_path = tmp_path / "results.csv"

    for task in T0_SCHEDULE:
        for i, status in enumerate(["pass"] * 4 + ["fail"]):
            resultslog.append(
                log_path,
                _measured_row(
                    model_tag="model-a", task=task, repetition_index=i, status=status
                ),
            )
        for i in range(5):
            resultslog.append(
                log_path,
                _measured_row(
                    model_tag="model-b", task=task, repetition_index=i, status="pass"
                ),
            )

    output = _run_report(log_path)
    assert "close call" not in output


def test_close_call_notice_absent_beyond_20_points(tmp_path):
    log_path = tmp_path / "results.csv"

    for i, status in enumerate(["pass"] * 2 + ["fail"] * 3):
        resultslog.append(
            log_path,
            _row(model_tag="model-a", harness="pi", repetition_index=i, status=status),
        )
    for i in range(5):
        resultslog.append(
            log_path,
            _row(model_tag="model-b", harness="pi", repetition_index=i, status="pass"),
        )

    output = _run_report(log_path)
    assert "close call" not in output


def test_empty_and_missing_log_prints_friendly_message(tmp_path):
    header_only = tmp_path / "header-only.csv"
    with header_only.open("w", newline="") as f:
        csv.writer(f, lineterminator="\n").writerow(resultslog.COLUMNS)

    output = _run_report(header_only)
    assert "no runs yet" in output

    missing = tmp_path / "does-not-exist.csv"
    output = _run_report(missing)
    assert "no runs yet" in output


# --- direct bench rows (harness == "direct") -------------------------------


def _mixed_log_with_direct_rows(log_path):
    """Harness cells: model-a/pi at 100%, model-b/pi at 40% (gap 60 -> no
    close call among real cells). Direct bench: model-a/direct at 80% - if
    it wrongly competed, it would sit 20 points behind the top cell and
    trigger the close-call notice."""
    for i in range(5):
        resultslog.append(
            log_path,
            _row(model_tag="model-a", harness="pi", repetition_index=i, status="pass",
                 ollama_tokens_per_sec=21.0),
        )
    for i, status in enumerate(["pass", "pass", "fail", "fail", "fail"]):
        resultslog.append(
            log_path,
            _row(model_tag="model-b", harness="pi", repetition_index=i, status=status),
        )
    for i, status in enumerate(["pass"] * 4 + ["fail"]):
        resultslog.append(
            log_path,
            _row(
                model_tag="model-a",
                harness="direct",
                task_pack="benches",
                task="speed",
                repetition_index=i,
                status=status,
                decode_tokens_per_sec=500.0,
                ollama_tokens_per_sec=21.0,
            ),
        )


def test_direct_rows_excluded_from_main_table_shown_in_benches_section(tmp_path):
    log_path = tmp_path / "results.csv"
    _mixed_log_with_direct_rows(log_path)

    output = _run_report(log_path)
    lines = output.splitlines()

    bench_header_idx = next(
        i for i, line in enumerate(lines) if line.startswith("direct benches")
    )
    main_lines = lines[:bench_header_idx]
    bench_lines = lines[bench_header_idx:]

    # The main table has the two harness cells and no direct row.
    assert any(line.startswith("model-a") and " pi " in line for line in main_lines)
    assert any(line.startswith("model-b") and " pi " in line for line in main_lines)
    assert not any(" direct " in line for line in main_lines)

    # The benches section carries the direct cell, clearly labeled.
    assert any(
        line.startswith("model-a") and " direct " in line for line in bench_lines
    )
    assert any("4/5 (80%)" in line for line in bench_lines)


def test_direct_rows_do_not_trigger_close_call(tmp_path):
    # model-a/direct is within 20 points of the top cell; the real runner-up
    # is 60 points behind. A close call here would mean the bench competed.
    log_path = tmp_path / "results.csv"
    _mixed_log_with_direct_rows(log_path)

    output = _run_report(log_path)
    assert "close call" not in output


# --- --format json ---------------------------------------------------------


def test_json_format_parses_and_matches_table_numbers(tmp_path):
    log_path = tmp_path / "results.csv"
    _mixed_log_with_direct_rows(log_path)

    payload = json.loads(_run_report(log_path, fmt="json"))

    assert set(payload) == {"cells", "benches", "error_notice", "close_call"}

    # Same F2 order and the same numbers the table shows.
    cells = payload["cells"]
    assert [(c["model_tag"], c["harness"]) for c in cells] == [
        ("model-a", "pi"),
        ("model-b", "pi"),
    ]
    top = cells[0]
    assert top["local"] is True
    assert top["passes"] == 5
    assert top["valid_runs"] == 5
    assert top["pass_rate"] == 1.0
    assert top["decode_tps_mean"] == 50.0
    assert top["ollama_tokens_per_sec_median"] == 21.0
    assert top["peak_memory_mb_mean"] == 4096
    assert top["cost_usd_sum"] is None
    assert top["last_run"] == "2026-07-17"
    assert top["errors"] == 0

    runner_up = cells[1]
    assert runner_up["passes"] == 2
    assert runner_up["valid_runs"] == 5
    assert runner_up["pass_rate"] == 0.4

    # Direct bench rows land in "benches", not "cells".
    assert [(b["model_tag"], b["harness"]) for b in payload["benches"]] == [
        ("model-a", "direct")
    ]
    assert payload["benches"][0]["pass_rate"] == 0.8
    assert payload["benches"][0]["decode_tps_mean"] == 500.0
    assert payload["benches"][0]["ollama_tokens_per_sec_median"] == 21.0

    assert payload["error_notice"] is None
    assert payload["close_call"] is None


def test_json_format_close_call_satisfied_after_five_reps(tmp_path):
    log_path = tmp_path / "results.csv"
    for task in T0_SCHEDULE:
        for i, status in enumerate(["pass"] * 4 + ["fail"]):
            resultslog.append(
                log_path,
                _measured_row(
                    model_tag="model-a", task=task, repetition_index=i, status=status
                ),
            )
        for i in range(5):
            resultslog.append(
                log_path,
                _measured_row(
                    model_tag="model-b", task=task, repetition_index=i, status="pass"
                ),
            )

    payload = json.loads(_run_report(log_path, fmt="json"))
    assert payload["close_call"] is None


def test_json_format_empty_log_is_still_json(tmp_path):
    missing = tmp_path / "does-not-exist.csv"
    payload = json.loads(_run_report(missing, fmt="json"))
    assert payload == {
        "cells": [],
        "benches": [],
        "error_notice": None,
        "close_call": None,
    }


def test_cli_report_format_flag_wiring():
    parser = cli.build_parser()
    assert parser.parse_args(["report"]).format == "table"
    assert parser.parse_args(["report", "--format", "json"]).format == "json"


def test_unfinished_close_call_still_requests_more_repetitions(tmp_path):
    log_path = tmp_path / "rows.csv"
    for model in ("a", "b"):
        for rep in range(3):
            resultslog.append(log_path, _row(model_tag=model, repetition_index=rep))
    assert "close call" in _run_report(log_path)


def test_replaced_error_no_longer_requests_rerun(tmp_path):
    log_path = tmp_path / "rows.csv"
    resultslog.append(log_path, _row(status="error", timestamp="2026-07-17T00:00:00Z"))
    resultslog.append(log_path, _row(status="pass", timestamp="2026-07-18T00:00:00Z"))
    assert "re-run:" not in _run_report(log_path)
    assert len(resultslog.read(log_path)) == 2


def test_close_call_compares_models_within_the_same_mini_policy(tmp_path):
    log_path = tmp_path / "rows.csv"

    def row(model_tag, status, repetition_index, failfast):
        condition = (
            "protocol=3;mini-failfast-after-cancel=1"
            if failfast
            else "protocol=3"
        )
        measured = _measured_row(
            model_tag=model_tag,
            harness="mini-swe-agent",
            status=status,
            repetition_index=repetition_index,
            condition=condition,
        )
        parameters = json.loads(measured["sampling_params"])
        if failfast:
            parameters["overrides"] = {"mini_failfast_after_cancel": True}
        measured["sampling_params"] = json.dumps(parameters)
        return measured

    for repetition_index, failfast_a_status in enumerate(["pass", "pass", "fail"]):
        resultslog.append(log_path, row("model-a", "pass", repetition_index, False))
        resultslog.append(
            log_path,
            row("model-a", failfast_a_status, repetition_index, True),
        )
        resultslog.append(
            log_path,
            row("model-b", failfast_a_status, repetition_index, True),
        )

    payload = json.loads(_run_report(log_path, fmt="json"))

    assert "model-a/mini-swe-agent and model-b/mini-swe-agent" in payload["close_call"]


# Intent: "narrow [the fail-fast split] to mini results only" (deferred review
# finding mini-policy-split-excludes-other-harnesses): a tie with an unaffected
# harness still gets rerun advice, whichever mini policy it was measured under.
@pytest.mark.parametrize("failfast", [False, True])
def test_close_call_compares_other_harnesses_with_either_mini_policy(
    tmp_path, failfast
):
    log_path = tmp_path / "rows.csv"
    condition = "protocol=3;mini-failfast-after-cancel=1" if failfast else "protocol=3"
    for repetition_index, status in enumerate(["pass", "pass", "fail"]):
        mini = _measured_row(
            harness="mini-swe-agent",
            status=status,
            repetition_index=repetition_index,
            condition=condition,
        )
        if failfast:
            parameters = json.loads(mini["sampling_params"])
            parameters["overrides"] = {"mini_failfast_after_cancel": True}
            mini["sampling_params"] = json.dumps(parameters)
        resultslog.append(log_path, mini)
        resultslog.append(
            log_path,
            _measured_row(status=status, repetition_index=repetition_index),
        )

    close_call = json.loads(_run_report(log_path, fmt="json"))["close_call"]

    assert "model-a/mini-swe-agent" in close_call
    assert "model-a/pi" in close_call


# Intent: "let unaffected harnesses participate in both groups" (same finding),
# without printing their advice once per group.
def test_close_call_between_other_harnesses_is_given_once(tmp_path):
    log_path = tmp_path / "rows.csv"
    for repetition_index, status in enumerate(["pass", "pass", "fail"]):
        for model_tag in ("model-a", "model-b"):
            resultslog.append(
                log_path,
                _measured_row(
                    model_tag=model_tag,
                    status=status,
                    repetition_index=repetition_index,
                ),
            )
        mini = _measured_row(
            model_tag="model-c",
            harness="mini-swe-agent",
            status="fail",
            repetition_index=repetition_index,
            condition="protocol=3;mini-failfast-after-cancel=1",
        )
        parameters = json.loads(mini["sampling_params"])
        parameters["overrides"] = {"mini_failfast_after_cancel": True}
        mini["sampling_params"] = json.dumps(parameters)
        resultslog.append(log_path, mini)

    close_call = json.loads(_run_report(log_path, fmt="json"))["close_call"]

    assert len(close_call.splitlines()) == 1


T0_SCHEDULE = {
    "create_file": 60,
    "edit_code": 180,
    "implement_function": 180,
    "multi_step": 240,
    "write_tests": 360,
}


def _measured_row(**overrides):
    overrides = dict(overrides)
    max_tokens = overrides.pop("max_tokens", None)
    row = _row(
        task_pack_version="2",
        harness_version="1.0",
        model_digest="digest-a",
        condition="protocol=3",
        temperature=0.2,
        thinking="off",
        context_length=4096,
        sampling_params=json.dumps(
            {
                "protocol": 3,
                "route": "http://local",
                "agent_timeouts": T0_SCHEDULE,
                "effective": {
                    "temperature": 0.2,
                    "thinking": False,
                    "context_length": 4096,
                    "max_tokens": 8192,
                },
            }
        ),
    )
    row.update(overrides)
    if "sampling_params" not in overrides:
        parameters = json.loads(row["sampling_params"])
        for key in ("temperature", "thinking", "context_length"):
            if key in overrides and overrides[key] is not None:
                parameters["effective"][key] = overrides[key]
        if max_tokens is not None:
            parameters["effective"]["max_tokens"] = max_tokens
        row["sampling_params"] = json.dumps(parameters)
    return row


def test_measurements_separate_settings_versions_digests_routes_and_timeouts(tmp_path):
    log = tmp_path / "rows.csv"
    baseline = _measured_row()
    variants = [
        {"temperature": 0.7},
        {"thinking": "on"},
        {"context_length": 8192},
        {"max_tokens": 4096},
        {"harness_version": "2.0"},
        {"model_digest": "digest-b"},
        {
            "sampling_params": json.dumps(
                {
                    "protocol": 3,
                    "route": "http://other",
                    "agent_timeouts": {"create_file": 60},
                }
            )
        },
        {
            "sampling_params": json.dumps(
                {
                    "protocol": 3,
                    "route": "http://local",
                    "agent_timeouts": {"create_file": 90},
                }
            )
        },
    ]
    for row in [
        baseline,
        *[_measured_row(**variant, status="fail") for variant in variants],
    ]:
        resultslog.append(log, row)
    payload = json.loads(_run_report(log, fmt="json"))
    assert len(payload["cells"]) == 9
    assert all(cell["valid_runs"] == 1 for cell in payload["cells"])
    assert payload["cells"][0]["pass_rate"] == 1
    assert payload["cells"][0]["measurement"]["temperature"] == 0.2
    assert payload["cells"][0]["measurement"]["max_tokens"] == 8192


@pytest.mark.parametrize(
    ("plain", "noted"),
    [
        ("protocol=3", "protocol=3;regraded=2026-11-21"),
        (
            "protocol=3;context_override=not-applied:mlx-ignores-num_ctx",
            "protocol=3;context_enforcement=unconfirmed:model-parameter"
            ";context_override=not-applied:mlx-ignores-num_ctx",
        ),
    ],
)
def test_a_note_about_one_run_does_not_split_its_score(tmp_path, plain, noted):
    """The second note split 235 of 428 saved sessions into two scores."""
    log = tmp_path / "rows.csv"
    resultslog.append(log, _measured_row(status="fail", condition=plain))
    resultslog.append(log, _measured_row(status="pass", condition=noted))

    payload = json.loads(_run_report(log, fmt="json"))

    assert len(payload["cells"]) == 1
    assert payload["cells"][0]["valid_runs"] == 2
    assert payload["cells"][0]["pass_rate"] == 0.5


def test_regraded_blank_condition_keeps_historical_identity(tmp_path):
    log = tmp_path / "rows.csv"
    original = _row(status="fail", condition="")
    regraded = _row(status="pass", condition=";regraded=2026-11-21")
    resultslog.append(log, original)
    resultslog.append(log, regraded)

    payload = json.loads(_run_report(log, fmt="json"))

    assert len(payload["cells"]) == 1
    assert payload["cells"][0]["valid_runs"] == 2
    assert report._measurement_identity(original) == report._measurement_identity(regraded)
    assert report._comparison_identity(original) == report._comparison_identity(regraded)


def test_error_replacement_requires_same_measurement(tmp_path):
    log = tmp_path / "rows.csv"
    failed = _measured_row(status="error", timestamp="2026-10-01T00:00:00Z")
    resultslog.append(log, failed)
    for changes in [
        {"temperature": 0.7},
        {"thinking": "on"},
        {"context_length": 8192},
        {"max_tokens": 4096},
        {"harness_version": "2.0"},
        {"model_digest": "digest-b"},
        {
            "sampling_params": json.dumps(
                {
                    "protocol": 3,
                    "route": "http://other",
                    "agent_timeouts": {"create_file": 60},
                }
            )
        },
        {
            "sampling_params": json.dumps(
                {
                    "protocol": 3,
                    "route": "http://local",
                    "agent_timeouts": {"create_file": 90},
                }
            )
        },
    ]:
        resultslog.append(
            log,
            _measured_row(**changes, status="pass", timestamp="2026-10-02T00:00:00Z"),
        )
    assert json.loads(_run_report(log, fmt="json"))["error_notice"] is not None
    resultslog.append(
        log, {**failed, "status": "pass", "timestamp": "2026-10-03T00:00:00Z"}
    )
    assert json.loads(_run_report(log, fmt="json"))["error_notice"] is None


def test_adapter_conditions_do_not_block_comparable_cross_harness_notice(tmp_path):
    log = tmp_path / "rows.csv"
    resultslog.append(log, _measured_row(condition="pi-settings=flags;protocol=3"))
    resultslog.append(
        log,
        _measured_row(
            harness="opencode", harness_version="5.0", condition="protocol=3"
        ),
    )
    payload = json.loads(_run_report(log, fmt="json"))
    assert len(payload["cells"]) == 2
    assert "model-a/pi" in payload["close_call"]
    assert "model-a/opencode" in payload["close_call"]


def test_error_only_task_keeps_five_repetition_advice_unsatisfied(tmp_path):
    log = tmp_path / "rows.csv"
    for harness in ["pi", "opencode"]:
        for task in ["create_file", "edit_code", "implement_function", "multi_step"]:
            for rep in range(5):
                resultslog.append(
                    log, _measured_row(harness=harness, task=task, repetition_index=rep)
                )
        resultslog.append(
            log,
            _measured_row(
                harness=harness,
                task="write_tests",
                status="error",
                temperature=None,
                thinking=None,
                context_length=None,
            ),
        )
    payload = json.loads(_run_report(log, fmt="json"))
    assert len(payload["cells"]) == 2
    assert all(
        cell["valid_runs"] == 20 and cell["errors"] == 1 for cell in payload["cells"]
    )
    assert payload["close_call"] is not None


def test_timeouts_share_resolved_settings_without_claiming_application(tmp_path):
    log = tmp_path / "rows.csv"
    timeout = _measured_row(
        status="fail",
        failure_reason="timeout",
        wall_time_s=60,
        temperature=None,
        thinking=None,
        context_length=None,
    )
    success = _measured_row(status="pass", wall_time_s=20)
    resultslog.append(log, timeout)
    resultslog.append(log, success)
    rows = resultslog.read(log)
    assert all(
        rows[0][key] is None for key in ("temperature", "thinking", "context_length")
    )
    payload = json.loads(_run_report(log, fmt="json"))
    assert len(payload["cells"]) == 1
    cell = payload["cells"][0]
    assert (cell["valid_runs"], cell["pass_rate"], cell["seconds_per_passing_run"]) == (
        2,
        0.5,
        80,
    )
    assert {
        key: cell["measurement"][key]
        for key in ("temperature", "thinking", "context_length")
    } == {
        "temperature": 0.2,
        "thinking": "off",
        "context_length": 4096,
    }


def test_timeouts_remain_comparable_across_harnesses(tmp_path):
    log = tmp_path / "rows.csv"
    for harness, condition in [
        ("pi", "pi-settings=pinned;protocol=3"),
        ("opencode", "protocol=3"),
    ]:
        resultslog.append(
            log,
            _measured_row(
                harness=harness,
                condition=condition,
                status="fail",
                failure_reason="timeout",
                wall_time_s=60,
                temperature=None,
                thinking=None,
                context_length=None,
            ),
        )
        resultslog.append(
            log, _measured_row(harness=harness, condition=condition, wall_time_s=20)
        )
    payload = json.loads(_run_report(log, fmt="json"))
    assert len(payload["cells"]) == 2
    assert all(
        cell["pass_rate"] == 0.5 and cell["seconds_per_passing_run"] == 80
        for cell in payload["cells"]
    )
    assert payload["close_call"] is not None


@pytest.mark.parametrize("tier", [0, 1, 2, 3, 4])
def test_every_scheduled_task_in_tier_requires_five_scored_attempts(tmp_path, tier):
    log = tmp_path / "rows.csv"
    pack = "coding-python" if tier == 0 else "coding-python-ladder"
    task_names = (
        list(T0_SCHEDULE)
        if tier == 0
        else [f"t{tier}_one", f"t{tier}_two", f"t{tier}_three"]
    )
    schedule = {task: 60 for task in task_names}
    if tier:
        schedule[f"t{1 if tier != 1 else 2}_other"] = 240
    metadata = json.loads(_measured_row()["sampling_params"])
    metadata["agent_timeouts"] = schedule
    parameters = json.dumps(metadata)
    for harness in ["pi", "opencode"]:
        for rep in range(5):
            resultslog.append(
                log,
                _measured_row(
                    harness=harness,
                    task_pack=pack,
                    task=task_names[0],
                    repetition_index=rep,
                    sampling_params=parameters,
                ),
            )
    assert json.loads(_run_report(log, fmt="json"))["close_call"] is not None
    for harness in ["pi", "opencode"]:
        for task in task_names[1:]:
            for rep in range(5):
                resultslog.append(
                    log,
                    _measured_row(
                        harness=harness,
                        task_pack=pack,
                        task=task,
                        repetition_index=rep,
                        sampling_params=parameters,
                    ),
                )
    assert json.loads(_run_report(log, fmt="json"))["close_call"] is None


@pytest.mark.parametrize("version", ["1", "2"])
def test_historical_incomplete_sweep_still_requires_repetitions(tmp_path, version):
    log = tmp_path / "rows.csv"
    for harness in ["pi", "opencode"]:
        for rep in range(5):
            resultslog.append(
                log,
                _row(harness=harness, task_pack_version=version, repetition_index=rep),
            )
    assert json.loads(_run_report(log, fmt="json"))["close_call"] is not None


@pytest.mark.parametrize("version", ["1", "2", "unknown"])
@pytest.mark.parametrize("missing", [None, "absent", "error-only"])
def test_known_smoke_versions_count_complete_historical_repetitions(
    tmp_path, version, missing
):
    log = tmp_path / "rows.csv"
    for harness in ["pi", "opencode"]:
        for task in T0_SCHEDULE:
            if task == "write_tests" and missing == "absent":
                continue
            for rep in range(5):
                status = (
                    "error"
                    if task == "write_tests" and missing == "error-only"
                    else "pass"
                )
                resultslog.append(
                    log,
                    _row(
                        harness=harness,
                        task_pack_version=version,
                        task=task,
                        repetition_index=rep,
                        status=status,
                    ),
                )
    notice = json.loads(_run_report(log, fmt="json"))["close_call"]
    assert (notice is None) == (version != "unknown" and missing is None)
