"""Tests for workspace.py: fresh temp dir, flat seeding, keep-on-fail."""

import shutil
import textwrap

import grading
import workspace


def make_task(tmp_path, seeds):
    """Build a real on-disk task dir (task.toml + prompt + seed files) and
    load it through grading.load_task, so the test exercises the same Task
    object the runner hands to workspace.create.

    `seeds` are task-dir-relative paths; nested ones get their parent dirs
    created.
    """
    task_dir = tmp_path / "toy_task"
    task_dir.mkdir()
    (task_dir / "prompt.md").write_text("Create output.txt containing READY.")
    for seed in seeds:
        seed_path = task_dir / seed
        seed_path.parent.mkdir(parents=True, exist_ok=True)
        seed_path.write_text(f"seed content of {seed}")
    seeds_toml = ", ".join(f'"{s}"' for s in seeds)
    (task_dir / "task.toml").write_text(
        textwrap.dedent(
            f"""\
            id = "toy"
            prompt = "prompt.md"
            artifacts = ["output.txt"]
            timeout_s = 30
            seeds = [{seeds_toml}]
            """
        )
    )
    return grading.load_task(task_dir)


def test_create_copies_seeds_flat(tmp_path):
    task = make_task(tmp_path, seeds=["seed_a.txt", "data/input.csv"])
    ws = workspace.create(task)
    try:
        assert ws.is_dir()
        assert ws.name.startswith("evalrun-")
        # Workspace lives in system temp, not anywhere near the task dir.
        assert tmp_path not in ws.parents
        # Seeds land flat, by basename — the nested one loses its dir.
        assert (ws / "seed_a.txt").read_text() == "seed content of seed_a.txt"
        assert (ws / "input.csv").read_text() == "seed content of data/input.csv"
        assert not (ws / "data").exists()
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def test_create_gives_fresh_dir_each_time(tmp_path):
    task = make_task(tmp_path, seeds=[])
    ws1 = workspace.create(task)
    ws2 = workspace.create(task)
    try:
        assert ws1 != ws2
    finally:
        shutil.rmtree(ws1, ignore_errors=True)
        shutil.rmtree(ws2, ignore_errors=True)


def test_cleanup_deletes_on_pass(tmp_path):
    task = make_task(tmp_path, seeds=["seed_a.txt"])
    ws = workspace.create(task)
    result = workspace.cleanup(ws, passed=True)
    assert result is None
    assert not ws.exists()


def test_cleanup_keeps_on_fail(tmp_path):
    task = make_task(tmp_path, seeds=["seed_a.txt"])
    ws = workspace.create(task)
    try:
        result = workspace.cleanup(ws, passed=False)
        assert result == ws
        assert ws.is_dir()
        assert (ws / "seed_a.txt").exists()  # post-mortem contents intact
    finally:
        shutil.rmtree(ws, ignore_errors=True)
