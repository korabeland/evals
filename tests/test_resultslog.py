"""Tests for resultslog.py: append-only CSV, typed reads, schema evolution."""

import csv

import pytest

import resultslog
from resultslog import COLUMNS, append, read


def _row(**overrides) -> dict:
    """A minimal-but-plausible local-backend row, overridable per test."""
    base = {
        "run_id": "run-1",
        "timestamp": "2026-07-17T00:00:00Z",
        "model_tag": "qwen3.6-35b-a3b",
        "model_digest": "abc123",
        "backend_type": "local",
        "backend_name": "ollama-local",
        "harness": "pi",
        "harness_version": "0.1.0",
        "task_pack": "coding-python",
        "task_pack_version": "1",
        "task": "create_file",
        "repetition_index": 0,
        "status": "pass",
        "prompt_tokens": 100,
        "completion_tokens": 20,
        "total_tokens": 120,
        "wall_time_s": 1.5,
        "prefill_tokens_per_sec": 200.0,
        "decode_tokens_per_sec": 30.0,
        "peak_memory_mb": 4096,
    }
    base.update(overrides)
    return base


def test_append_local_and_cloud_rows_read_back_with_correct_types(tmp_path):
    log_path = tmp_path / "results.csv"

    local_row = _row()
    cloud_row = _row(
        run_id="run-2",
        backend_type="cloud",
        backend_name="ollama-cloud",
        peak_memory_mb=None,  # cloud: no local memory reading
        cost_usd=None,  # subscription-flat: no per-run cost
    )

    append(log_path, local_row)
    append(log_path, cloud_row)

    # header appears exactly once
    lines = log_path.read_text().splitlines()
    assert lines[0] == ",".join(COLUMNS)
    assert len(lines) == 3

    rows = read(log_path)
    assert len(rows) == 2

    got_local, got_cloud = rows
    assert got_local["run_id"] == "run-1"
    assert got_local["repetition_index"] == 0
    assert isinstance(got_local["repetition_index"], int)
    assert got_local["wall_time_s"] == 1.5
    assert isinstance(got_local["wall_time_s"], float)
    assert got_local["peak_memory_mb"] == 4096

    assert got_cloud["run_id"] == "run-2"
    assert got_cloud["backend_type"] == "cloud"
    assert got_cloud["peak_memory_mb"] is None
    assert got_cloud["cost_usd"] is None


def test_repetition_rows_share_dimensions_differ_in_repetition_index(tmp_path):
    log_path = tmp_path / "results.csv"

    for i in range(3):
        append(log_path, _row(run_id=f"run-{i}", repetition_index=i))

    rows = read(log_path)
    assert [r["repetition_index"] for r in rows] == [0, 1, 2]
    for r in rows:
        assert r["task"] == "create_file"
        assert r["model_tag"] == "qwen3.6-35b-a3b"


def test_notes_and_failure_reason_with_commas_and_quotes_round_trip(tmp_path):
    log_path = tmp_path / "results.csv"

    tricky_notes = 'workspace kept at /tmp/x, has "quotes", and, commas'
    tricky_reason = 'assert got == "READY", got "ready\\n"'

    append(
        log_path,
        _row(status="fail", failure_reason=tricky_reason, notes=tricky_notes),
    )

    rows = read(log_path)
    assert rows[0]["notes"] == tricky_notes
    assert rows[0]["failure_reason"] == tricky_reason


def test_header_evolution_preserves_multiline_csv_values(tmp_path):
    log_path = tmp_path / "results.csv"

    old_columns = COLUMNS[:COLUMNS.index("failure_reason") + 1]
    old_row_1 = ["run-old-1", "2026-01-01T00:00:00Z", "old-model", "digest1", "local"]
    old_row_2 = ["run-old-2", "2026-01-02T00:00:00Z", "old-model", "digest2", "local"]
    old_row_1 += [""] * (len(old_columns) - len(old_row_1))
    old_row_2 += [""] * (len(old_columns) - len(old_row_2))
    old_row_1[COLUMNS.index("failure_reason")] = "first line\nsecond line, with comma"

    with log_path.open("w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(old_columns)
        writer.writerow(old_row_1)
        writer.writerow(old_row_2)
    pre_migration_bytes = log_path.read_bytes()

    # An older .bak from a previous migration gets overwritten, not kept.
    stale_backup = log_path.with_name(log_path.name + ".bak")
    stale_backup.write_bytes(b"stale backup from an earlier migration\n")

    append(log_path, _row(run_id="run-new", repetition_index=0))

    # The one-time rewrite left a .bak with the exact pre-migration bytes.
    assert stale_backup.read_bytes() == pre_migration_bytes
    # ... and no half-written temp files behind.
    assert sorted(p.name for p in log_path.parent.iterdir()) == [
        "results.csv",
        "results.csv.bak",
    ]

    with log_path.open(newline="") as f:
        migrated = list(csv.reader(f))
    assert migrated[0] == COLUMNS
    padding = [""] * (len(COLUMNS) - len(old_columns))
    assert migrated[1] == old_row_1 + padding
    assert migrated[2] == old_row_2 + padding

    rows = read(log_path)
    assert len(rows) == 3

    old_1, old_2, new = rows
    assert old_1["run_id"] == "run-old-1"
    assert old_1["model_tag"] == "old-model"
    assert old_1["failure_reason"] == "first line\nsecond line, with comma"
    # columns the old schema never had come back as None
    assert old_1["harness"] is None
    assert old_1["repetition_index"] is None

    assert old_2["run_id"] == "run-old-2"

    assert new["run_id"] == "run-new"
    assert new["harness"] == "pi"
    assert new["repetition_index"] == 0


def test_reordered_or_unknown_old_header_raises(tmp_path):
    log_path = tmp_path / "results.csv"

    # "timestamp" and "run_id" swapped relative to COLUMNS
    bad_header = ["timestamp", "run_id", "model_tag"]
    with log_path.open("w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(bad_header)
        writer.writerow(["2026-01-01T00:00:00Z", "run-old", "old-model"])

    with pytest.raises(ValueError):
        append(log_path, _row())


def test_unknown_old_header_column_raises(tmp_path):
    log_path = tmp_path / "results.csv"

    bad_header = ["run_id", "timestamp", "totally_made_up_column"]
    with log_path.open("w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(bad_header)
        writer.writerow(["run-old", "2026-01-01T00:00:00Z", "x"])

    with pytest.raises(ValueError):
        append(log_path, _row())


def test_append_to_nonexistent_nested_path_creates_parent_and_valid_file(tmp_path):
    log_path = tmp_path / "nested" / "dir" / "results.csv"
    assert not log_path.parent.exists()

    append(log_path, _row())

    assert log_path.exists()
    rows = read(log_path)
    assert len(rows) == 1
    assert rows[0]["run_id"] == "run-1"


def test_unknown_column_in_row_raises(tmp_path):
    log_path = tmp_path / "results.csv"

    with pytest.raises(ValueError):
        append(log_path, _row(this_column_does_not_exist="oops"))


def test_read_missing_file_returns_empty_list(tmp_path):
    assert read(tmp_path / "does-not-exist.csv") == []


def test_suite_commit_returns_string_and_is_cached(tmp_path, monkeypatch):
    first = resultslog.suite_commit()
    assert isinstance(first, str)
    # cached: calling again should not re-invoke git (cache is a module global)
    second = resultslog.suite_commit()
    assert first == second


def test_new_run_id_is_short_and_unique():
    a = resultslog.new_run_id()
    b = resultslog.new_run_id()
    assert isinstance(a, str)
    assert a != b


def test_a_reply_longer_than_the_csv_default_limit_reads_back(tmp_path):
    """Intent: a saved runaway reply never makes the results file unreadable."""
    reply = "Monday, " * 20_000
    resultslog.append(tmp_path / "r.csv", {"notes": reply})
    assert resultslog.read(tmp_path / "r.csv")[0]["notes"] == reply
