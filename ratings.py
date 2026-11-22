"""The ratings file: the captain's scores, kept apart from every results file.

One row = one human rating of one result row. A rating is found by the same
five values that identify a result row (run_id, model_tag, harness, task,
repetition_index), so models and harnesses in one run cannot share a score.
`fingerprint` records which page files were rated, so a score can be traced to
the exact pages even after the workspace is gone.

Plain CSV, append-only like the results log. This module reads the file,
converts the older captain-ratings.json into it, and joins ratings to result
rows for the report.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import tempfile
from datetime import date
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent / "ratings.csv"

COLUMNS = [
    "run_id",
    "model_tag",
    "harness",
    "task",
    "repetition_index",
    "fingerprint",
    "rater",
    "date",
    "motion",
    "overall",
    "note",
]

# A (model, task) group needs at least this many rated pages before the report
# shows an average; fewer would let one page decide the number.
MIN_RATED = 5

PAGE_FILES = ("index.html", "styles.css", "app.js")


def fingerprint(page_dir: str | Path) -> str:
    """Short hash of the page files' names and bytes, in a fixed order."""
    digest = hashlib.sha256()
    for name in PAGE_FILES:
        path = Path(page_dir) / name
        digest.update(name.encode() + b"\0")
        if path.is_file():
            digest.update(b"present\0")
            digest.update(path.read_bytes())
        else:
            digest.update(b"missing\0")
        digest.update(b"\0")
    return digest.hexdigest()[:16]


def read(path: str | Path = DEFAULT_PATH) -> list[dict]:
    """All rating rows, with motion and overall as ints (None when blank)."""
    path = Path(path)
    if not path.is_file():
        return []
    with path.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        for key in ("motion", "overall"):
            value = (row.get(key) or "").strip()
            row[key] = int(value) if value else None
    return rows


def _write_new(path: Path, rows: list[dict]) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".ratings-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def convert_captain_json(
    ratings_json: str | Path,
    page_map: str | Path,
    pages_dir: str | Path,
    out: str | Path,
    *,
    rater: str = "captain",
    rated_on: str | None = None,
) -> int:
    """Turn captain-ratings.json into a ratings CSV; returns rows written.

    page_map maps each page id to its run_id, model_tag, harness, task and repetition_index.
    Refuses to overwrite an existing file: the ratings file is append-only.
    """
    out = Path(out)
    if out.exists():
        raise FileExistsError(f"{out} already exists; the ratings file is never overwritten")
    scores = json.loads(Path(ratings_json).read_text())
    mapping = {entry["page"]: entry for entry in json.loads(Path(page_map).read_text())}
    unknown = sorted(page for page in scores if page not in mapping)
    if unknown:
        raise ValueError(f"pages with no entry in the page map: {', '.join(unknown)}")
    pages_dir = Path(pages_dir)
    if not pages_dir.is_dir():
        raise FileNotFoundError(f"pages directory not found: {pages_dir}")
    fingerprints = {}
    for page in mapping:
        page_dir = pages_dir / page
        if not page_dir.is_dir():
            raise FileNotFoundError(f"page directory not found: {page_dir}")
        fingerprints[page] = fingerprint(page_dir)
    stamp = rated_on or date.today().isoformat()
    rows = []
    for page in sorted(scores):
        score, where = scores[page], mapping[page]
        rows.append(
            {
                "run_id": where["run_id"],
                "model_tag": where["model_tag"],
                "harness": where["harness"],
                "task": where["task"],
                "repetition_index": where["repetition_index"],
                "fingerprint": fingerprints[page],
                "rater": rater,
                "date": stamp,
                "motion": "" if score.get("motion") is None else score["motion"],
                "overall": "" if score.get("overall") is None else score["overall"],
                "note": score.get("note") or "",
            }
        )
    _write_new(out, rows)
    return len(rows)


def _key(row: dict) -> tuple[str, str, str, str, str]:
    return (
        row.get("run_id") or "",
        row.get("model_tag") or "",
        row.get("harness") or "",
        row.get("task") or "",
        str(row.get("repetition_index")),
    )


def summarize(result_rows: list[dict], rating_rows: list[dict]) -> dict:
    """Join ratings to result rows; one entry per (pack, model, task) group.

    Playground groups are summarized even when they have no ratings. Errors
    are not valid attempts, as in the main report. Where an attempt has
    several result rows, the latest valid one counts. Returns
    {"groups": [...], "unmatched": n}.
    """
    latest: dict[tuple, dict] = {}
    for row in result_rows:
        if row.get("status") == "error":
            continue
        key = _key(row)
        if key not in latest or (row.get("timestamp") or "") >= (latest[key].get("timestamp") or ""):
            latest[key] = row
    scores: dict[tuple, list[int]] = {}
    unmatched = 0
    for rating in rating_rows:
        result = latest.get(_key(rating))
        if result is None:
            unmatched += 1
            continue
        if rating.get("overall") is not None:
            score_key = (
                result.get("task_pack"),
                result.get("task_pack_version"),
                result["model_tag"],
                result["task"],
            )
            scores.setdefault(score_key, []).append(rating["overall"])
    groups: dict[tuple, dict] = {}
    for row in latest.values():
        if not (row.get("task_pack") or "").startswith("playground-build"):
            continue
        key = (row.get("task_pack"), row.get("task_pack_version"), row["model_tag"], row["task"])
        group = groups.setdefault(
            key,
            {
                "task_pack": row.get("task_pack"),
                "task_pack_version": row.get("task_pack_version"),
                "model_tag": row["model_tag"],
                "task": row["task"],
                "attempts": 0,
                "passes": 0,
            },
        )
        group["attempts"] += 1
        group["passes"] += row.get("status") == "pass"
    for key, group in groups.items():
        values = scores.get(key, [])
        group["pass_rate"] = group["passes"] / group["attempts"]
        group["rated"] = len(values)
        group["overall_mean"] = sum(values) / len(values) if len(values) >= MIN_RATED else None
    return {
        "groups": sorted(
            groups.values(),
            key=lambda g: (
                g["task_pack"] or "",
                g["task_pack_version"] or "",
                g["model_tag"],
                g["task"],
            ),
        ),
        "unmatched": unmatched,
    }


def describe(group: dict) -> str:
    """e.g. "41% pass, overall 2.1 (24 rated)"."""
    pass_part = f"{round(group['pass_rate'] * 100)}% pass"
    if group["overall_mean"] is None:
        return f"{pass_part}, not enough ratings ({group['rated']} rated)"
    return f"{pass_part}, overall {group['overall_mean']:.1f} ({group['rated']} rated)"
