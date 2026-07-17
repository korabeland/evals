"""Tests for report.py: the F2 comparison table over the results log."""

from __future__ import annotations

import csv
import io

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
    resultslog.append(log_path, _row(model_tag="model-a", harness="pi", status="pass", decode_tokens_per_sec=55.0))
    resultslog.append(log_path, _row(model_tag="model-a", harness="pi", status="pass", decode_tokens_per_sec=45.0))

    # model-b / pi: 2/2 pass, mean tok/s 40 -> ties on pass rate, loses tiebreak
    resultslog.append(log_path, _row(model_tag="model-b", harness="pi", status="pass", decode_tokens_per_sec=42.0))
    resultslog.append(log_path, _row(model_tag="model-b", harness="pi", status="pass", decode_tokens_per_sec=38.0))

    # model-a / qwen: 1/2 pass -> 50%
    resultslog.append(log_path, _row(model_tag="model-a", harness="qwen", status="pass"))
    resultslog.append(log_path, _row(model_tag="model-a", harness="qwen", status="fail", failure_reason="wrong_answer"))

    # model-b / qwen: 0/2 pass -> 0%
    resultslog.append(log_path, _row(model_tag="model-b", harness="qwen", status="fail", failure_reason="wrong_answer"))
    resultslog.append(log_path, _row(model_tag="model-b", harness="qwen", status="fail", failure_reason="wrong_answer"))

    output = _run_report(log_path)
    lines = [l for l in output.splitlines() if l.strip()]

    def line_index(model_tag, harness):
        for i, l in enumerate(lines):
            if l.startswith(f"{model_tag:<22} {harness:<10}"):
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
    lines = [l for l in output.splitlines() if l.strip()]

    local_line = next(l for l in lines if l.startswith("local-model"))
    cloud_line = next(l for l in lines if l.startswith("cloud-model"))

    assert "local" in local_line.split()  # local marker present
    assert "8192" in local_line
    assert "60.0" in local_line

    assert "30.0" in cloud_line  # tok/s still reported for cloud
    # memory and cost columns are blank for the cloud row: no stray "None"
    assert "None" not in cloud_line


def test_ae3_three_weeks_one_view_since_excludes_oldest(tmp_path):
    log_path = tmp_path / "results.csv"

    resultslog.append(log_path, _row(model_tag="week1-model", timestamp="2026-06-01T00:00:00Z"))
    resultslog.append(log_path, _row(model_tag="week2-model", timestamp="2026-06-10T00:00:00Z"))
    resultslog.append(log_path, _row(model_tag="week3-model", timestamp="2026-07-01T00:00:00Z"))

    all_output = _run_report(log_path)
    assert "week1-model" in all_output
    assert "week2-model" in all_output
    assert "week3-model" in all_output

    filtered_output = _run_report(log_path, since="2026-06-05")
    assert "week1-model" not in filtered_output
    assert "week2-model" in filtered_output
    assert "week3-model" in filtered_output


def test_error_rows_excluded_from_denominator_and_surfaced_in_notice(tmp_path):
    log_path = tmp_path / "results.csv"

    resultslog.append(log_path, _row(model_tag="model-a", harness="pi", status="pass"))
    resultslog.append(log_path, _row(model_tag="model-a", harness="pi", status="error", task="edit_code"))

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


def test_close_call_notice_within_20_points(tmp_path):
    log_path = tmp_path / "results.csv"

    for i, status in enumerate(["pass"] * 4 + ["fail"]):
        resultslog.append(log_path, _row(model_tag="model-a", harness="pi", repetition_index=i, status=status))
    for i in range(5):
        resultslog.append(log_path, _row(model_tag="model-b", harness="pi", repetition_index=i, status="pass"))

    output = _run_report(log_path)
    assert "close call" in output


def test_close_call_notice_absent_beyond_20_points(tmp_path):
    log_path = tmp_path / "results.csv"

    for i, status in enumerate(["pass"] * 2 + ["fail"] * 3):
        resultslog.append(log_path, _row(model_tag="model-a", harness="pi", repetition_index=i, status=status))
    for i in range(5):
        resultslog.append(log_path, _row(model_tag="model-b", harness="pi", repetition_index=i, status="pass"))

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
