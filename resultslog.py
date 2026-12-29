"""The append-only results CSV: fixed wide schema, atomic appends, typed reads.

One run = one row. The append-only rule is structural here — there is no
mutation/edit API, only `append` and `read`. Hand-fixing a demonstrably-wrong
row is still possible (open the file in an editor), but nothing in this
module offers to do it for you.

This module owns column order and typed reads. docs/design.md owns storage
policy; docs/ladder-build.md owns coding-run parameter semantics.
"""

from __future__ import annotations

import csv
import json
import io
import os
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

# Where runs save unless the settings file or --results names another file.
# Git ignores it, so a person's own runs never mix with the published results
# in results.csv. Repo-anchored (not cwd-relative) so run/bench/report all
# agree on the same file regardless of where the CLI was invoked from.
DEFAULT_PATH = Path(__file__).resolve().parent / "my-results.csv"


def aid_path(results_path: Path) -> Path:
    """The file for aided runs (--aid), which never share one with clean baselines."""
    return results_path.with_name("aid-" + results_path.name)


COLUMNS: list[str] = [
    # Identity / dimensions
    "run_id",
    "timestamp",
    "model_tag",
    "model_digest",
    "backend_type",
    "backend_name",
    "harness",
    "harness_version",
    "task_pack",
    "task_pack_version",
    "task",
    "repetition_index",
    # Run parameters
    "context_length",
    "temperature",
    "thinking",
    "seed",
    "suite_commit",
    "sampling_params",
    # Outcome
    "status",
    "failure_reason",
    # Performance / cost
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "wall_time_s",
    "prefill_tokens_per_sec",
    "decode_tokens_per_sec",
    "peak_memory_mb",
    "cost_usd",
    # Benchmark / ops
    "condition",
    "notes",
    "ollama_tokens_per_sec",
]

_COLUMN_SET = set(COLUMNS)

# Typed on read; everything else (including run_id/status/notes/etc.) stays str.
_INT_COLUMNS = {
    "repetition_index",
    "context_length",
    "seed",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "peak_memory_mb",
}
_FLOAT_COLUMNS = {
    "temperature",
    "wall_time_s",
    "prefill_tokens_per_sec",
    "decode_tokens_per_sec",
    "cost_usd",
    "ollama_tokens_per_sec",
}


# An answer pack row holds the model's whole reply, which can pass the csv
# module's default limit of 131072 characters and make the file unreadable.
csv.field_size_limit(2**31 - 1)


def _row_to_csv_line(values: list[str]) -> str:
    """Render one CSV line (header or data), quoting handled by the csv module.

    Always '\\n'-terminated regardless of platform, so append() output is
    predictable and the schema-evolution rewrite below can reason about line
    endings explicitly instead of guessing at csv.writer's default '\\r\\n'.
    """
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerow(values)
    return buf.getvalue()


def _read_header(path: Path) -> list[str] | None:
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        return next(reader, None)


def _evolve_schema_if_needed(path: Path) -> None:
    """One-time rewrite when an existing log predates the current schema.

    Valid only when the old header is an exact *prefix* of COLUMNS — that's
    the only shape a trailing-blank pad can correctly repair, and it's also
    the only shape the origin's front-loaded column design ever produces (new
    columns are added at the end). A reordered or unrecognized old header
    means guessing where a value belongs, so it raises instead.
    """
    old_header = _read_header(path)
    if old_header is None or old_header == COLUMNS:
        return  # empty file, or already current — append() handles both
    if old_header != COLUMNS[: len(old_header)]:
        raise ValueError(
            f"{path}: existing header {old_header!r} is not a prefix of the "
            f"current schema {COLUMNS!r} — refusing to guess how to migrate it"
        )

    with path.open("rb") as f:
        raw = f.read()
    reader = csv.reader(io.StringIO(raw.decode("utf-8"), newline=""))
    next(reader, None)
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(COLUMNS)
    for record in reader:
        if not record:
            continue
        if len(record) > len(old_header):
            raise ValueError(f"{path}: data row has more fields than its header")
        writer.writerow(record + [""] * (len(COLUMNS) - len(record)))
    migrated = output.getvalue().encode("utf-8")

    # This is the one place the append-only log gets rewritten, so it must
    # never be able to half-happen. Keep a .bak of the pre-migration bytes
    # (cheap insurance for the history; an older .bak gets overwritten),
    # then write the migrated content to a temp file in the same directory
    # and os.replace() it over the original - atomic on POSIX, so a crash
    # mid-migration leaves either the old file or the new one, never a
    # truncated in-between.
    backup_path = path.with_name(path.name + ".bak")
    backup_path.write_bytes(raw)

    fd, tmp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(migrated)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        os.unlink(tmp_name)
        raise


def with_grade_duration(sampling_params: str | None, duration_s: float) -> str:
    """Return the sampling_params JSON with grade_duration_s added.

    Reuses the existing JSON column so no CSV column is added; readers that
    ignore unknown keys are unaffected. Unparseable input is replaced.
    """
    try:
        data = json.loads(sampling_params) if sampling_params else {}
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["grade_duration_s"] = duration_s
    return json.dumps(data, sort_keys=True)


def append(path: str | Path, row: dict) -> None:
    """Append one row. Creates the parent dir and/or file+header as needed.

    Missing keys in `row` become blank cells; unknown keys raise (catches
    column-name typos before they silently vanish into a blank cell). Each
    call is a single open-append-close, so a killed sweep loses at most the
    in-flight run.
    """
    unknown = sorted(set(row) - _COLUMN_SET)
    if unknown:
        raise ValueError(f"unknown column(s) in row: {unknown}")

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    file_has_content = path.exists() and path.stat().st_size > 0
    if file_has_content:
        _evolve_schema_if_needed(path)

    values = []
    for col in COLUMNS:
        v = row.get(col)
        values.append("" if v is None or v == "" else str(v))
    line = _row_to_csv_line(values)

    with path.open("a", encoding="utf-8", newline="") as f:
        if not file_has_content:
            f.write(_row_to_csv_line(COLUMNS))
        f.write(line)


def typed(raw_row: dict) -> dict:
    """One row of CSV text with its numbers parsed and its blanks as None."""
    typed_row: dict = {}
    for key, value in raw_row.items():
        if value is None or value == "":
            typed_row[key] = None
        elif key in _INT_COLUMNS:
            typed_row[key] = int(value)
        elif key in _FLOAT_COLUMNS:
            typed_row[key] = float(value)
        else:
            typed_row[key] = value
    return typed_row


def read(path: str | Path) -> list[dict]:
    """Read the whole log back with typed values for the report.

    Blank cells become None; int/float columns are parsed; everything else
    stays a string. A missing file reads as an empty list (nothing has run
    yet is not an error).
    """
    path = Path(path)
    if not path.exists():
        return []

    rows: list[dict] = []
    with path.open("r", encoding="utf-8", newline="") as f:
        for raw_row in csv.DictReader(f):
            rows.append(typed(raw_row))
    return rows


_suite_commit_cache: str | None = None


def suite_commit() -> str:
    """Short git SHA of the eval suite itself, cached for the process.

    Ties every row to the exact grader/adapter code that produced it. Returns
    "" (not an error) when git isn't available — a missing suite_commit
    shouldn't ever be the thing that kills a sweep.
    """
    global _suite_commit_cache
    if _suite_commit_cache is None:
        try:
            result = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=Path(__file__).resolve().parent,
                capture_output=True,
                text=True,
                check=True,
            )
            _suite_commit_cache = result.stdout.strip()
        except (subprocess.CalledProcessError, FileNotFoundError, OSError):
            _suite_commit_cache = ""
    return _suite_commit_cache


def new_run_id() -> str:
    """A short, unique-enough run id: UTC timestamp + a random suffix."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    return f"{stamp}-{uuid.uuid4().hex[:6]}"
