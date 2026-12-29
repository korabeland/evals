"""Bring the night folder's new result rows into the live logs, and check rows before publication."""
from __future__ import annotations

import csv
import getpass
import io
from pathlib import Path
import re
import socket

import resultslog

# The logs night jobs share with the live folder. Every other night results file
# is collected under night-results/, away from same-named local files.
SHARED = ("results.csv", "playground-results.csv", "aid-results.csv", "playground-v5-results.csv")
EXTRA_DIR = "night-results"


def night_own_name(name: str) -> str:
    """The night folder's own file for a shared log.

    Git does not track it, so night runs that save there leave the folder able
    to fast-forward after their rows are published. The form matches the file
    that --aid derives from night-results.csv.
    """
    return name.replace("results.csv", "night-results.csv")

_HOME = re.compile(r"/(?:Users|home)/[^/\s'\"\\]+")
_PRIVATE = {
    "an email address": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}"),
    "a key or token": re.compile(
        r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}"
        r"|hf_[A-Za-z0-9]{20,}|nvapi-[\w-]{20,}|AKIA[0-9A-Z]{16})"
        r"|-----BEGIN [A-Z ]*PRIVATE KEY|Bearer [A-Za-z0-9._-]{20,}"
    ),
}


def night_sources(night: Path, results_name: str) -> list[Path]:
    """The night files that feed this live results file."""
    path = Path(results_name)
    if results_name in SHARED:
        names = [path.name, night_own_name(path.name)]
    elif path.parent.as_posix() == EXTRA_DIR:
        names = [path.name]
    else:
        return []
    return [night / name for name in names if (night / name).is_file()]


def extra_results(repo: Path, night: Path) -> list[str]:
    """Live paths for night results files that no publish job names."""
    names = set()
    shared = {*SHARED, *map(night_own_name, SHARED)}
    # Collected files stay listed so a pending commit is retried even if the
    # night copy has since been removed.
    for folder in (night, repo / EXTRA_DIR):
        for path in folder.glob("*results*.csv"):
            name = path.name
            # Trial and memory-check runs are diagnostics, not results.
            if name in shared or name.startswith("results-archive") or "smoke" in name or "memcheck" in name:
                continue
            names.add(name)
    return [f"{EXTRA_DIR}/{name}" for name in sorted(names)]


def private_content(row: dict) -> str | None:
    """Say what kind of private content a row holds, never the content itself."""
    for column, value in row.items():
        if not value:
            continue
        # The schema has no prompt or answer column, so an unknown one may be either.
        if column not in resultslog.COLUMNS:
            return "a column outside the results schema"
        if _HOME.search(value):
            return "a home folder path"
        for kind, pattern in _PRIVATE.items():
            if pattern.search(value):
                return kind
        for kind, name in (("this account's name", getpass.getuser()),
                           ("this computer's name", socket.gethostname().split(".")[0])):
            if len(name) >= 4 and re.search(rf"(?i)\b{re.escape(name)}\b", value):
                return kind
    return None


def without_home(row: dict) -> dict:
    # Sandbox refusals quote paths under the home folder, which names the account.
    return {column: _HOME.sub("~", value) for column, value in row.items() if value}


def identity(row: dict) -> frozenset:
    """A row's whole content, so an appended correction counts as a new row."""
    return frozenset(without_home(row).items())


def new_rows(source: Path, published: set) -> tuple[list[dict], list[str]]:
    """Rows of a night file not yet published, and why any others are held back."""
    text = source.read_text(encoding="utf-8")
    records = list(csv.reader(io.StringIO(text)))
    # A night job may be writing right now: its unfinished last line waits.
    if text and not text.endswith("\n"):
        records.pop()
    if not records:
        return [], []
    header = records[0]
    if header != resultslog.COLUMNS[:len(header)]:
        raise ValueError(f"night file {source.name} does not have the results columns")
    rows, held, seen = [], [], set(published)
    for number, record in enumerate(records[1:], start=2):
        if len(record) != len(header):
            held.append(f"{source.name} record {number} is incomplete")
            continue
        row = without_home(dict(zip(header, record)))
        key = identity(row)
        if key in seen:
            continue
        kind = private_content(row)
        if kind:
            held.append(f"{source.name} record {number} holds {kind}")
            continue
        seen.add(key)
        rows.append(row)
    return rows, held
