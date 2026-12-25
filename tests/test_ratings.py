"""The ratings file: conversion from saved JSON scores, the join, and the report line."""

import csv
import io
import json
import contextlib
import runpy
import sys
import types
from unittest.mock import patch

import pytest

import cli
import grading
import ratings
import report
import runner


def _page(root, name, text="x"):
    folder = root / name
    folder.mkdir(parents=True)
    for file in ratings.PAGE_FILES:
        (folder / file).write_text(f"{name}{file}{text}")


def _result(run, task, rep, model="m1", harness="pi", status="pass", pack="playground-build-v5", stamp="2026-11-22T00:00:00"):
    return {
        "run_id": run, "task": task, "repetition_index": rep, "model_tag": model, "harness": harness,
        "status": status, "task_pack": pack, "task_pack_version": "1", "timestamp": stamp,
    }


def _convert(tmp_path, scores, pages=None):
    pages_dir = tmp_path / "pages"
    names = list(scores)
    for name in names:
        _page(pages_dir, name)
    page_map = [
        {"page": name, "run_id": "r1", "model_tag": "m1", "harness": "pi", "task": "t1_triangle_orbit", "repetition_index": index}
        for index, name in enumerate(names)
    ]
    (tmp_path / "scores.json").write_text(json.dumps(scores))
    (tmp_path / "map.json").write_text(json.dumps(page_map))
    out = tmp_path / "ratings.csv"
    count = ratings.convert_json(tmp_path / "scores.json", tmp_path / "map.json", pages_dir, out, rated_on="2026-11-22")
    return count, out


def test_convert_writes_one_row_per_page_with_a_fingerprint_and_blank_overall(tmp_path):
    count, out = _convert(tmp_path, {
        "p-a1": {"motion": 3, "overall": 4, "note": "good"},
        "p-a2": {"motion": 0, "note": ""},
    })
    assert count == 2
    rows = list(csv.DictReader(out.open()))
    assert list(rows[0]) == ratings.COLUMNS
    assert (rows[0]["run_id"], rows[0]["model_tag"], rows[0]["harness"], rows[0]["repetition_index"], rows[0]["overall"], rows[0]["rater"]) == ("r1", "m1", "pi", "0", "4", "reviewer")
    assert rows[1]["overall"] == "" and rows[1]["motion"] == "0"
    assert len(rows[0]["fingerprint"]) == 16 and rows[0]["fingerprint"] != rows[1]["fingerprint"]
    assert [r["overall"] for r in ratings.read(out)] == [4, None]


def test_fingerprint_changes_when_a_page_file_changes(tmp_path):
    _page(tmp_path, "a")
    before = ratings.fingerprint(tmp_path / "a")
    (tmp_path / "a" / "app.js").write_text("changed")
    assert ratings.fingerprint(tmp_path / "a") != before


def test_fingerprint_distinguishes_missing_files_and_conversion_accepts_them(tmp_path):
    pages = tmp_path / "pages"
    _page(pages, "rated")
    present_fingerprint = ratings.fingerprint(pages / "rated")
    (pages / "rated" / "app.js").unlink()
    missing_fingerprint = ratings.fingerprint(pages / "rated")
    assert missing_fingerprint != present_fingerprint
    (pages / "rated" / "app.js").write_text("")
    assert ratings.fingerprint(pages / "rated") != missing_fingerprint
    (pages / "rated" / "app.js").unlink()

    (tmp_path / "scores.json").write_text(json.dumps({"rated": {"overall": 3}}))
    (tmp_path / "map.json").write_text(json.dumps([
        {"page": "rated", "run_id": "r1", "model_tag": "m1", "harness": "pi", "task": "t1", "repetition_index": 0},
    ]))
    assert ratings.convert_json(
        tmp_path / "scores.json", tmp_path / "map.json", pages, tmp_path / "out.csv"
    ) == 1
    with (tmp_path / "out.csv").open(newline="") as handle:
        (row,) = csv.DictReader(handle)
    assert row["fingerprint"] == missing_fingerprint


def test_convert_never_overwrites_and_rejects_pages_missing_from_the_map(tmp_path):
    _, out = _convert(tmp_path, {"p-a1": {"motion": 1, "overall": 1}})
    with pytest.raises(FileExistsError):
        ratings.convert_json(tmp_path / "scores.json", tmp_path / "map.json", tmp_path / "pages", out)
    (tmp_path / "scores.json").write_text(json.dumps({"ghost": {"motion": 1, "overall": 1}}))
    with pytest.raises(ValueError):
        ratings.convert_json(tmp_path / "scores.json", tmp_path / "map.json", tmp_path / "pages", tmp_path / "new.csv")


def _rating(run, task, rep, overall):
    return {"run_id": run, "model_tag": "m1", "harness": "pi", "task": task, "repetition_index": str(rep), "motion": 1, "overall": overall}


def test_summary_joins_ratings_to_results_and_shows_average_with_count():
    results = [_result("r1", "t1", rep, status="pass" if rep < 2 else "fail") for rep in range(6)]
    results.append(_result("r1", "t1", 9, status="error"))
    scores = [_rating("r1", "t1", rep, overall) for rep, overall in enumerate([1, 2, 3, 2, 2, 1])]
    scores.append(_rating("gone", "t1", 0, 5))
    summary = ratings.summarize(results, scores)
    (group,) = summary["groups"]
    assert (group["attempts"], group["passes"], group["rated"]) == (6, 2, 6)
    assert ratings.describe(group) == "33% pass, overall 1.8 (6 rated)"
    assert summary["unmatched"] == 1


def test_summary_keeps_same_run_task_and_attempt_separate_by_model():
    results = [_result("r1", "t1", 0, model=model) for model in ("m1", "m2")]
    scores = [{**_rating("r1", "t1", 0, score), "model_tag": model} for model, score in (("m1", 2), ("m2", 5))]
    summary = ratings.summarize(results, scores)
    groups = {group["model_tag"]: group for group in summary["groups"]}
    assert summary["unmatched"] == 0
    assert {model: group["rated"] for model, group in groups.items()} == {"m1": 1, "m2": 1}
    assert all(group["overall_mean"] is None for group in groups.values())


def test_summary_keeps_same_run_model_task_and_attempt_separate_by_harness():
    results = [
        _result("r1", "t1", 0, harness="pi", status="pass"),
        _result("r1", "t1", 0, harness="goose", status="fail"),
    ]
    scores = [
        {**_rating("r1", "t1", 0, 2), "harness": "pi"},
        {**_rating("r1", "t1", 0, 5), "harness": "goose"},
    ]
    summary = ratings.summarize(results, scores)
    (group,) = summary["groups"]
    assert summary["unmatched"] == 0
    assert (group["attempts"], group["passes"], group["rated"], group["pass_rate"]) == (2, 1, 2, 0.5)


def test_summary_keeps_overlapping_tasks_separate_by_pack():
    results = []
    scores = []
    for pack, run, outcomes, overall in (
        ("playground-build-v4", "r-v4", ["pass", "fail", "fail", "fail", "fail"], 2),
        ("playground-build-v5", "r-v5", ["pass", "pass", "pass", "pass", "fail"], 4),
    ):
        for rep, status in enumerate(outcomes):
            results.append(_result(run, "t5_bearing_control", rep, status=status, pack=pack))
            scores.append(_rating(run, "t5_bearing_control", rep, overall))
    summary = ratings.summarize(results, scores)
    groups = {group["task_pack"]: group for group in summary["groups"]}
    assert set(groups) == {"playground-build-v4", "playground-build-v5"}
    assert (groups["playground-build-v4"]["pass_rate"], groups["playground-build-v4"]["overall_mean"]) == (0.2, 2)
    assert (groups["playground-build-v5"]["pass_rate"], groups["playground-build-v5"]["overall_mean"]) == (0.8, 4)


def test_summary_includes_unrated_playground_groups():
    results = [_result("r1", "t1", 0), _result("r1", "t2", 0, model="m2")]
    summary = ratings.summarize(results, [])
    assert [(group["model_tag"], group["task"], group["rated"]) for group in summary["groups"]] == [
        ("m1", "t1", 0), ("m2", "t2", 0)
    ]


def test_summary_says_not_enough_ratings_below_the_minimum():
    results = [_result("r1", "t1", rep) for rep in range(6)]
    scores = [_rating("r1", "t1", rep, 5) for rep in range(ratings.MIN_RATED - 1)]
    (group,) = ratings.summarize(results, scores)["groups"]
    assert group["overall_mean"] is None
    assert ratings.describe(group) == f"100% pass, not enough ratings ({ratings.MIN_RATED - 1} rated)"


def test_blank_overall_is_not_counted_and_unrated_packs_are_left_out():
    results = [_result("r1", "t1", rep) for rep in range(ratings.MIN_RATED + 1)] + [_result("r2", "t1", 0, pack="coding-python")]
    scores = [_rating("r1", "t1", rep, 3) for rep in range(ratings.MIN_RATED)]
    scores.append({**_rating("r1", "t1", ratings.MIN_RATED, None)})
    summary = ratings.summarize(results, scores)
    (group,) = summary["groups"]
    assert group["rated"] == ratings.MIN_RATED and group["overall_mean"] == 3


def test_report_shows_zero_ratings_when_file_is_missing_or_has_no_matching_rows(tmp_path):
    import resultslog
    path = tmp_path / "results.csv"
    base = {column: None for column in resultslog.COLUMNS}
    for rep in range(6):
        row = {**base, **_result("r1", "t1", rep), "backend_type": "local", "backend_name": "local",
               "task_pack_version": "1", "model_digest": "d", "harness_version": "1", "condition": "c"}
        resultslog.append(path, row)
    ratings_csv = tmp_path / "ratings.csv"
    with ratings_csv.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=ratings.COLUMNS)
        writer.writeheader()
        for rep in range(6):
            # Files written before the rater could be named hold "captain" and must still load.
            writer.writerow({"run_id": "r1", "model_tag": "m1", "harness": "pi", "task": "t1", "repetition_index": rep, "fingerprint": "f", "rater": "captain",
                             "date": "2026-11-22", "motion": 2, "overall": 4, "note": ""})
    plain, rated = io.StringIO(), io.StringIO()
    report.run(path=path, out=plain, ratings_path=tmp_path / "missing.csv")
    report.run(path=path, out=rated, ratings_path=ratings_csv)
    assert "not enough ratings (0 rated)" in plain.getvalue()
    assert "100% pass, overall 4.0 (6 rated)" in rated.getvalue()
    as_json = io.StringIO()
    report.run(path=path, out=as_json, fmt="json", ratings_path=ratings_csv)
    assert json.loads(as_json.getvalue())["ratings"]["groups"][0]["rated"] == 6


def test_report_labels_rating_groups_with_their_pack(tmp_path):
    import resultslog
    results_path = tmp_path / "results.csv"
    base = {column: None for column in resultslog.COLUMNS}
    result_rows = [
        _result("r-v4", "t5_bearing_control", 0, pack="playground-build-v4"),
        _result("r-v5", "t5_bearing_control", 0, pack="playground-build-v5"),
    ]
    for result in result_rows:
        resultslog.append(results_path, {
            **base, **result, "backend_type": "local", "backend_name": "local", "model_digest": "d",
            "harness_version": "1", "condition": "c",
        })
    ratings_path = tmp_path / "ratings.csv"
    with ratings_path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=ratings.COLUMNS)
        writer.writeheader()
        for result in result_rows:
            writer.writerow({
                "run_id": result["run_id"], "model_tag": "m1", "harness": "pi", "task": result["task"],
                "repetition_index": 0, "fingerprint": "f", "rater": "reviewer", "date": "2026-11-22",
                "motion": 3, "overall": 4, "note": "",
            })
    output = io.StringIO()
    report.run(path=results_path, out=output, ratings_path=ratings_path)
    assert "playground-build-v4 v1" in output.getvalue()
    assert "playground-build-v5 v1" in output.getvalue()


def test_cli_convert_ratings_command(tmp_path, capsys):
    _convert(tmp_path, {"p-a1": {"motion": 1, "overall": 2}})
    out = tmp_path / "cli-ratings.csv"
    code = cli.main(["convert-ratings", "--ratings-json", str(tmp_path / "scores.json"), "--page-map", str(tmp_path / "map.json"),
                     "--pages-dir", str(tmp_path / "pages"), "--out", str(out), "--date", "2026-11-22"])
    assert code == 0 and "wrote 1 ratings" in capsys.readouterr().out
    assert cli.main(["convert-ratings", "--ratings-json", str(tmp_path / "scores.json"), "--page-map", str(tmp_path / "map.json"),
                     "--pages-dir", str(tmp_path / "pages"), "--out", str(out)]) == 1


def test_finished_late_marker_does_not_split_a_report_cell():
    base = {"condition": "protocol=x"}
    late = {"condition": "protocol=x;finished_late=1"}
    assert report._condition_identity(base) == report._condition_identity(late)
