"""Write the results scorecard: one web page that needs no server and no network.

The page shows one task set at a time as a table of models by agent, from the
person's own results or from the published ones, never the two added together.
The scoring rules (what may share a score, the likely range) come from
report.py; this module only arranges the rows and viewer.html draws them.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import json
import re
import webbrowser
from collections import defaultdict
from pathlib import Path

import night_results
import publish_results
import report
import resultslog
import setup_check
from answer_packs import PACKS

TEMPLATE = Path(__file__).resolve().with_name("viewer.html")
RUN_COMMAND = (
    f"uv run cli.py run --model {setup_check.DEFAULT_MODEL} "
    f"--harness {setup_check.DEFAULT_HARNESS} --pack coding-python"
)

# In the order the page lists them. A task set or agent missing here still
# shows, after these, under its own id.
TASK_SETS = {
    "coding-python": "Coding tasks",
    "coding-python-ladder": "Coding ladder",
    "playground-build": "Python tool builds",
    "playground-build-v4": "3D page builds v4",
    "playground-build-v5": "3D page builds v5",
    "playground-build-v5.1": "3D page builds v5.1",
    "web-build": "Small web pages",
    "ifbench": "Following instructions (IFBench)",
    "natural-plan-calendar-scheduling": "Planning meetings (Natural Plan)",
    "tool": "Calling a tool",
    "classify-router": "Choosing a model",
    "classify-judge": "Judging other runs",
    "speed": "Speed check",
}
AGENTS = {
    "pi": "Pi",
    "opencode": "OpenCode",
    "mini-swe-agent": "mini-swe-agent",
    "qwen-code": "Qwen-Code",
    "goose": "Goose",
    "claude-code": "Claude Code",
    "direct": "No agent",
}
REASONS = {
    "wrong_answer": "wrong answer",
    "wrong_prediction": "wrong prediction",
    "timeout": "timeout",
    "request_timeout": "model request timed out",
    "grader_timeout": "the check timed out",
    "truncated": "reply cut off",
    "invalid_response": "unusable reply",
    "input_trimmed": "question cut short",
    "no_artifact": "no file made",
    "no_tool_calls": "never used a tool",
    "crash": "crash",
    "page.exception": "error in the page",
    "animation_not_observed": "nothing moved",
    "blank_canvas": "blank page",
    "no_canvas": "no drawing area",
    "browser_grader_crash": "the check crashed",
}
_LONG_REASONS = (
    (re.compile(r"Loop detection halted the run"), "agent stopped itself: repeated the same step"),
    (re.compile(r"^no_input_response"), "no reaction to input"),
    (re.compile(r"^pytest_missing"), "test tool missing"),
    (re.compile(r"^upstream response failed|upstream connection failed"), "model server error"),
    (re.compile(r"requested settings cannot be confirmed|does not match requested"), "model settings not confirmed"),
    (re.compile(r"^exit code"), "agent stopped with an error"),
)
_BENCH_ITEM = re.compile(r"(?:^|;)(?:item|prompt_size)=([^;]*)")
_AID = re.compile(r"(?:^|;)aid=([^;]*)")
_RESULT = {"pass": 0, "fail": 1}  # anything else is an error, never a failure


def load(repo: Path, results_file: Path, *, all_mine: bool, only: bool = False) -> tuple[list[dict], list[dict]]:
    """The person's own rows and the published ones, each row once.

    Published rows are the ones committed to the repository. Every other row in
    a results file is the person's own. all_mine says they named results_file as
    theirs, so its rows are theirs even once published; only leaves out their
    other files.
    """
    repo, results_file = repo.resolve(), results_file.resolve()
    committed = _committed(repo, results_file)
    published = {night_results.identity(row): row for rows in committed.values() for row in rows}
    paths = {results_file}
    if not only:
        # Aided runs and answer packs write to files of their own.
        paths |= {repo / name for name in committed} | _own_files(repo)
        paths |= {resultslog.aid_path(results_file), *repo.glob("results-*.csv")}
    mine = {}
    for path in sorted(paths):
        for row in _read(path):
            key = night_results.identity(row)
            if key not in published or (all_mine and path == results_file):
                mine[key] = row
    return [_typed(row) for row in mine.values()], [_typed(row) for row in published.values()]


def _own_files(repo: Path) -> set[Path]:
    """Where runs save when nothing names another file. No download ships these."""
    default = repo / resultslog.DEFAULT_PATH.name
    answer_packs = {repo / f"results-{name}.csv" for _, _, name in PACKS.values()}
    return {default, resultslog.aid_path(default)} | answer_packs


def _committed(repo: Path, results_file: Path) -> dict[str, list[dict]]:
    if (repo / ".git").exists():
        return publish_results.committed_rows(repo, "HEAD")
    # A downloaded copy has no history, so the rows it came with are the
    # published ones. Those all name the commit of the suite that made them,
    # which a run in this copy cannot. The files runs write to are left out as
    # well: inside another Git folder, a run records that folder's commit.
    own = {results_file, resultslog.aid_path(results_file), *_own_files(repo)}
    own.discard(repo / "aid-results.csv")  # published, and beside results.csv
    return {
        path.relative_to(repo).as_posix(): [row for row in _read(path) if row.get("suite_commit")]
        for path in sorted({*repo.glob("*results*.csv"), *repo.glob("*results*/*results*.csv")})
        if path not in own
    }


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    # Line endings are normalized as they are in committed text. Otherwise a
    # published row with a multi-line note would look unpublished.
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _typed(row: dict) -> dict:
    return resultslog.typed(night_results.without_home(row))


def build(mine: list[dict], published: list[dict]) -> dict:
    """Everything the page draws. Long text is stored once and pointed to."""
    texts: dict[str, int] = {}
    return {
        "command": RUN_COMMAND,
        "sources": [
            {"name": "Your results", "sets": _task_sets(mine, texts)},
            {"name": "Published results", "sets": _task_sets(published, texts)},
        ],
        "texts": list(texts),
    }


def _task_sets(rows: list[dict], texts: dict[str, int]) -> list[dict]:
    by_set = defaultdict(list)
    for row in rows:
        by_set[_set_key(row)].append(_scorecard_row(row))
    order = {pack: i for i, pack in enumerate(TASK_SETS)}
    newest_first = sorted(by_set, key=lambda key: _natural(key[1]), reverse=True)
    return [
        _task_set(key, by_set[key], texts)
        for key in sorted(newest_first, key=lambda key: (order.get(key[0], len(order)), key[0], key[2]))
    ]


def _set_key(row: dict) -> tuple[str, str, str]:
    """Which task set a row belongs to: id, version, and tier where tiers are scored apart."""
    pack = row.get("task_pack") or ""
    if pack == "benches":
        pack = row.get("task") or pack
    tier = report.tier_for(row) if pack == "coding-python-ladder" else ""
    return pack, row.get("task_pack_version") or "", tier


def _scorecard_row(row: dict) -> dict:
    """The row, with a bench's item as its task: it says what was asked, not how."""
    condition = row.get("condition") or ""
    item = _BENCH_ITEM.search(condition)
    if row.get("task_pack") != "benches" or not item:
        return row
    size = "prompt_size=" in item.group()
    return {
        **row,
        "task": f"{item.group(1)}-word prompt" if size else item.group(1),
        "condition": _BENCH_ITEM.sub("", condition),
    }


def _task_set(key: tuple[str, str, str], rows: list[dict], texts: dict[str, int]) -> dict:
    pack, version, tier = key
    name = TASK_SETS.get(pack, pack)
    if tier:
        name += f" tier {tier[1:]}"
    if version:
        name += f", version {version}"
    by_pair = defaultdict(list)
    for row in rows:
        by_pair[row.get("model_tag") or "", _agent(row)].append(row)
    ids = list(AGENTS)
    agents = sorted(
        {agent for _, agent in by_pair},
        key=lambda a: (ids.index(a[0]) if a[0] in ids else len(ids), a),
    )
    models = sorted({model for model, _ in by_pair})
    tasks = sorted({row.get("task") or "" for row in rows}, key=_natural)
    task_index = {task: i for i, task in enumerate(tasks)}
    return {
        "name": name,
        "newest": max((row.get("timestamp") or "")[:10] for row in rows),
        "models": models,
        "agents": [AGENTS.get(agent, agent) + (f" + {aid}" if aid else "") for agent, aid in agents],
        "tasks": tasks,
        "cells": [
            [models.index(model), agents.index(agent), _groups(pair_rows, task_index, texts)]
            for (model, agent), pair_rows in by_pair.items()
        ],
    }


def _agent(row: dict) -> tuple[str, str]:
    # An aided run gets a column of its own, so it never replaces the plain score.
    aid = _AID.search(row.get("condition") or "")
    return row.get("harness") or "", aid.group(1) if aid else ""


def _groups(rows: list[dict], task_index: dict[str, int], texts: dict[str, int]) -> list[dict]:
    """One entry per setup, the score first, then the others from new to old.

    The score is the newest setup with a scored run: a newer one that only
    produced errors has no score to show.
    """
    def rank(item):
        members = item[1]
        return any(r.get("status") in _RESULT for r in members), max(r.get("timestamp") or "" for r in members)

    groups = sorted(report.group_by_setup(rows).items(), key=rank, reverse=True)
    groups[1:] = sorted(groups[1:], key=lambda item: rank(item)[1], reverse=True)
    out = []
    for setup, members in groups:
        members = sorted(members, key=lambda r: r.get("timestamp") or "", reverse=True)
        scored = [r for r in members if r.get("status") in _RESULT]
        passes = sum(r.get("status") == "pass" for r in scored)
        out.append({
            "passes": passes,
            "scored": len(scored),
            "errors": len(members) - len(scored),
            "range": [round(x, 4) for x in report.pass_interval(passes, len(scored))] if scored else None,
            "last": (members[0].get("timestamp") or "")[:10],
            "differs": report.setup_differences(setup, groups[0][0]),
            "runs": [_run(r, task_index, texts) for r in members],
        })
    return out


def _run(row: dict, task_index: dict[str, int], texts: dict[str, int]) -> list:
    raw = row.get("failure_reason") or ""
    reason = _reason(raw)
    details = [row.get("notes") or ""]
    if raw and raw not in REASONS and raw != reason:
        details.insert(0, raw)
    unconfirmed = "context_enforcement=unconfirmed" in (row.get("condition") or "")

    def text(value):
        return texts.setdefault(value, len(texts)) if value else -1

    return [
        (row.get("timestamp") or "")[:10],
        task_index[row.get("task") or ""],
        _RESULT.get(row.get("status"), 2),
        text(reason),
        _short(row.get("wall_time_s")),
        _short(row.get("decode_tokens_per_sec")),
        text("\n".join(d for d in details if d)),
        int(unconfirmed),
    ]


def _reason(raw: str) -> str:
    if raw in REASONS:
        return REASONS[raw]
    for pattern, plain in _LONG_REASONS:
        if pattern.search(raw):
            return plain
    line = raw.split("\n", 1)[0].replace("_", " ")
    return line if len(line) <= 60 else line[:59] + "…"


def _short(number: float | None) -> float | int | None:
    if number is None:
        return None
    return round(number) if number >= 10 else round(number, 1)


def _natural(text: str) -> list:
    """Sort key that puts version 10 after version 9."""
    return [(int(part), "") if part.isdigit() else (-1, part) for part in re.split(r"(\d+)", text) if part]


def render(data: dict) -> str:
    """The finished page.

    Results text can come from a model or a web page it made, so it travels as
    data the browser never parses as markup, and the page's own policy allows
    this one script and no network at all.
    """
    page = TEMPLATE.read_text(encoding="utf-8")
    script = page.split("<script>", 1)[1].split("</script>", 1)[0]
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    payload = json.dumps(data, separators=(",", ":"))
    for char in "<>&":
        payload = payload.replace(char, f"\\u{ord(char):04x}")
    return page.replace("SCRIPT_HASH", digest, 1).replace("RESULTS_DATA", payload, 1)


def write(repo: Path, results_file: Path, out: Path, *, all_mine: bool, only: bool = False, show: bool = True) -> int:
    page = render(build(*load(repo, results_file, all_mine=all_mine, only=only)))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    print(f"wrote {out}")
    if show and not webbrowser.open(out.as_uri()):
        print("No browser opened. Open that file in one to see the scorecard.")
    return 0
