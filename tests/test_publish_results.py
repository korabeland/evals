"""Exercise publication against real disposable Git remotes, never GitHub."""
import csv
from pathlib import Path
import subprocess

import pytest
import cli
import publish_results
import resultslog


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


@pytest.fixture
def repos(tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(remote)], check=True, capture_output=True)
    live = tmp_path / "live"
    subprocess.run(["git", "clone", str(remote), str(live)], check=True, capture_output=True)
    git(live, "config", "user.name", "Test")
    git(live, "config", "user.email", "test@example.com")
    (live / "results.csv").write_text("run_id,timestamp,model_tag\nold,2026-10-01,model\n")
    (live / "other.txt").write_text("original\n")
    git(live, "add", ".")
    git(live, "commit", "-m", "initial")
    git(live, "push", "origin", "main")
    peer = tmp_path / "peer"
    subprocess.run(["git", "clone", str(remote), str(peer)], check=True, capture_output=True)
    git(peer, "config", "user.name", "Test")
    git(peer, "config", "user.email", "test@example.com")
    return live, peer, remote


def append(repo, row="new,2026-10-05,model\n"):
    with (repo / "results.csv").open("a") as stream:
        stream.write(row)


def publish(repo):
    assert publish_results.publish(repo) == 0


def advance(peer, file="other.txt", content="remote change\n"):
    (peer / file).write_text(content)
    git(peer, "add", file)
    git(peer, "commit", "-m", "remote change")
    git(peer, "push", "origin", "main")


@pytest.mark.parametrize("case", ["branch", "detached", "staged", "no_rows", "edited"])
def test_refusal_fails_and_changes_nothing(repos, case, capsys):
    """Intent (EVAL-17): a night job that cannot publish must report failure;
    only having nothing new to publish is a success."""
    live, _, remote = repos
    head = git(live, "rev-parse", "HEAD")
    if case != "no_rows":
        append(live)
    if case == "branch":
        git(live, "checkout", "-b", "feature")
    elif case == "detached":
        git(live, "checkout", "--detach")
    elif case == "staged":
        (live / "other.txt").write_text("staged")
        git(live, "add", "other.txt")
    elif case == "edited":
        (live / "results.csv").write_text("run_id,timestamp,model_tag\nchanged,date,model\n")
    status = git(live, "status", "--porcelain")
    content = (live / "results.csv").read_bytes()
    assert publish_results.publish(live) == (0 if case == "no_rows" else 1)
    assert ("skipped:" if case == "no_rows" else "failed:") in capsys.readouterr().out
    assert git(live, "rev-parse", "HEAD") == head == git(remote, "rev-parse", "main")
    assert git(live, "status", "--porcelain") == status
    assert (live / "results.csv").read_bytes() == content


def test_commit_only_results(repos):
    live, _, remote = repos
    append(live)
    (live / "other.txt").write_text("dirty")
    (live / "untracked.txt").write_text("leave me")
    git(live, "add", "results.csv")
    publish(live)
    assert git(live, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD") == "results.csv"
    assert git(remote, "rev-parse", "main") == git(live, "rev-parse", "HEAD")
    assert (live / "other.txt").read_text() == "dirty"
    assert (live / "untracked.txt").read_text() == "leave me"
    message = git(live, "log", "-1", "--format=%B")
    assert message.startswith("chore(results): nightly ") and "(1 rows)" in message
    assert "Co-authored" not in message


@pytest.mark.parametrize("results_name", ["results.csv", "playground-results.csv"])
def test_publish_accepts_value_preserving_schema_evolution(repos, capsys, results_name):
    live, _, remote = repos
    path = live / results_name
    if results_name != "results.csv":
        path.write_text("run_id,timestamp,model_tag\nold,2026-10-01,model\n")
        git(live, "add", results_name)
        git(live, "commit", "-m", "initial playground results")
        git(live, "push", "origin", "main")
    path.write_text(
        "run_id,timestamp,model_tag,ollama_tokens_per_sec\n"
        "old,2026-10-01,model,\n"
        "new,2026-10-05,model,21\n"
    )

    assert publish_results.publish(live, results_name) == 0

    assert "committed 1 new rows" in capsys.readouterr().out
    assert git(remote, "rev-parse", "main") == git(live, "rev-parse", "HEAD")
    assert len(publish_results._rows(path.read_text())) == 2


def test_publish_named_results_file_commits_only_that_file(repos, monkeypatch):
    live, _, remote = repos
    monkeypatch.setattr(cli, "REPO_ROOT", live)
    separate = live / "playground-results.csv"
    separate.write_text("run_id,timestamp,model_tag\nnew,2026-10-05,model\n")

    assert cli.main(["publish-results", "--results", "playground-results.csv"]) == 0

    assert git(live, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD") == "playground-results.csv"
    assert git(remote, "rev-parse", "main") == git(live, "rev-parse", "HEAD")
    assert (live / "results.csv").read_text() == "run_id,timestamp,model_tag\nold,2026-10-01,model\n"
    assert git(live, "status", "--porcelain") == ""


def test_rebase_with_dirty_unrelated_file(repos, capsys):
    live, peer, remote = repos
    (peer / "new.txt").write_text("remote")
    git(peer, "add", "new.txt")
    git(peer, "commit", "-m", "add file")
    git(peer, "push", "origin", "main")
    remote_head = git(remote, "rev-parse", "main")
    append(live)
    (live / "other.txt").write_text("dirty")
    publish(live)
    assert "replayed" in capsys.readouterr().out
    assert git(live, "rev-parse", "HEAD^") == remote_head
    assert git(remote, "rev-parse", "main") == git(live, "rev-parse", "HEAD")
    assert (live / "other.txt").read_text() == "dirty"
    assert (live / "new.txt").read_text() == "remote"
    assert git(live, "diff", "--cached", "--name-only") == ""


def test_conflict_abort_preserves_commit_and_files(repos, capsys):
    live, peer, remote = repos
    append(peer, "remote,date,model\n")
    git(peer, "add", "results.csv")
    git(peer, "commit", "-m", "remote results")
    git(peer, "push", "origin", "main")
    append(live)
    (live / "other.txt").write_text("dirty")
    content = (live / "results.csv").read_bytes()
    assert publish_results.publish(live) == 1
    local = git(live, "rev-parse", "HEAD")
    status = git(live, "status", "--porcelain")
    assert "rebase aborted" in capsys.readouterr().out
    assert (live / "results.csv").read_bytes() == content
    assert (live / "other.txt").read_text() == "dirty"
    assert publish_results.publish(live) == 1
    assert git(live, "rev-parse", "HEAD") == local
    assert git(live, "status", "--porcelain") == status
    assert not list(live.glob(".publish-results-*"))
    assert not Path(git(live, "rev-parse", "--absolute-git-dir"), "rebase-merge").exists()


def test_push_failure_retries_without_new_rows(repos, capsys):
    live, _, remote = repos
    hook = remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    original = git(remote, "rev-parse", "main")
    append(live)
    content = (live / "results.csv").read_bytes()
    assert publish_results.publish(live) == 1
    assert "push failed" in capsys.readouterr().out
    local = git(live, "rev-parse", "HEAD")
    assert local != original == git(remote, "rev-parse", "main")
    assert (live / "results.csv").read_bytes() == content
    hook.unlink()
    publish(live)
    assert git(remote, "rev-parse", "main") == local
    assert git(live, "rev-parse", "HEAD") == local


def test_staged_filename_with_leading_space_skips(repos, capsys):
    live, _, _ = repos
    append(live)
    (live / " results.csv").write_text("unrelated")
    git(live, "add", " results.csv")
    head = git(live, "rev-parse", "HEAD")
    assert publish_results.publish(live) == 1
    assert "other than results.csv are staged" in capsys.readouterr().out
    assert git(live, "rev-parse", "HEAD") == head


def test_rebase_updates_clean_remote_files(repos):
    live, peer, remote = repos
    advance(peer)
    append(live)
    publish(live)
    assert (live / "other.txt").read_text() == "remote change\n"
    assert git(live, "status", "--porcelain") == ""
    assert git(live, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")


def test_rebase_refuses_to_overwrite_dirty_remote_file(repos, capsys):
    live, peer, remote = repos
    advance(peer)
    remote_head = git(remote, "rev-parse", "main")
    (live / "other.txt").write_text("local dirty\n")
    append(live)
    content = (live / "results.csv").read_bytes()
    assert publish_results.publish(live) == 1
    assert "failed" in capsys.readouterr().out
    assert (live / "other.txt").read_text() == "local dirty\n"
    assert (live / "results.csv").read_bytes() == content
    assert git(remote, "rev-parse", "main") == remote_head
    assert git(live, "diff", "--cached", "--name-only") == ""
    assert git(live, "log", "-1", "--format=%s").startswith("chore(results): nightly")


def test_unrelated_local_commit_never_pushed(repos, capsys):
    live, _, remote = repos
    remote_head = git(remote, "rev-parse", "main")
    (live / "other.txt").write_text("local code\n")
    git(live, "add", "other.txt")
    git(live, "commit", "-m", "local code")
    local = git(live, "rev-parse", "HEAD")
    append(live)
    assert publish_results.publish(live) == 1
    assert "commits other than results-only" in capsys.readouterr().out
    assert git(live, "rev-parse", "HEAD") == local
    assert git(remote, "rev-parse", "main") == remote_head


def test_retry_multiple_results_commits_after_remote_advance(repos):
    live, peer, remote = repos
    hook = remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    append(live)
    assert publish_results.publish(live) == 1
    hook.unlink()
    advance(peer)
    remote_head = git(remote, "rev-parse", "main")
    append(live, "next,date,model\n")
    publish(live)
    assert git(live, "rev-parse", "HEAD~2") == remote_head
    assert git(remote, "rev-parse", "main") == git(live, "rev-parse", "HEAD")
    assert len(publish_results._rows((live / "results.csv").read_text())) == 3


def test_fetch_failure_preserves_results_and_index_for_retry(repos, capsys):
    live, _, remote = repos
    append(live)
    git(live, "add", "results.csv")
    head = git(live, "rev-parse", "HEAD")
    status = git(live, "status", "--porcelain")
    content = (live / "results.csv").read_bytes()
    git(live, "remote", "set-url", "origin", str(remote.parent / "missing.git"))
    assert publish_results.publish(live) == 1
    assert "failed; results retained for retry" in capsys.readouterr().out
    assert git(live, "rev-parse", "HEAD") == head == git(remote, "rev-parse", "main")
    assert git(live, "status", "--porcelain") == status
    assert (live / "results.csv").read_bytes() == content
    git(live, "remote", "set-url", "origin", str(remote))
    publish(live)
    assert git(remote, "rev-parse", "main") == git(live, "rev-parse", "HEAD")


@pytest.mark.parametrize("case,expected", [("success", 0), ("no_rows", 0), ("rejected", 1)])
def test_cli_returns_publication_status(repos, monkeypatch, case, expected):
    live, _, remote = repos
    monkeypatch.setattr(cli, "REPO_ROOT", live)
    if case != "no_rows":
        append(live)
    if case == "rejected":
        hook = remote / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
    assert cli.main(["publish-results"]) == expected
    if expected == 0:
        assert git(remote, "rev-parse", "main") == git(live, "rev-parse", "HEAD")
    else:
        assert git(remote, "rev-parse", "main") != git(live, "rev-parse", "HEAD")


# Real published rows, so night rows have the shape and content a run records.
with (Path(__file__).resolve().parents[1] / "results.csv").open(newline="") as stream:
    REAL = [row for _, row in zip(range(4), csv.DictReader(stream))]
OLD, NEW, OTHER, LAST = REAL


def write_rows(path, *rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    for row in rows:
        resultslog.append(path, row)


def remote_rows(remote, name):
    return publish_results._rows(git(remote, "show", f"main:{name}") + "\n")


def runs(rows):
    return [(row["run_id"], row["task"]) for row in rows]


@pytest.fixture
def night(repos, tmp_path):
    """Live results log and a published December file, beside a night folder."""
    live, peer, remote = repos
    (live / "results.csv").unlink()
    write_rows(live / "results.csv", OLD)
    write_rows(live / "results-2026-12" / "answers-results.csv", OTHER)
    git(live, "add", "results.csv", "results-2026-12")
    git(live, "commit", "-m", "published results")
    git(live, "push", "origin", "main")
    git(peer, "pull", "origin", "main")
    return live, peer, remote, tmp_path / "lab-nights" / "evals"


def test_night_rows_are_published_once(night, monkeypatch):
    """Intent (EVAL-18): results written in the night folder reach the repository
    through the nightly publish command, without repeating published rows."""
    live, _, remote, folder = night
    monkeypatch.setattr(cli, "REPO_ROOT", live)
    write_rows(folder / "results.csv", OLD, NEW)
    write_rows(folder / "results-ifbench.csv", OTHER, LAST)
    write_rows(folder / "ratings.csv", NEW)
    write_rows(folder / "smoke-results.csv", NEW)
    with (folder / "results.csv").open("a") as stream:
        stream.write("20261224T0300,half-written")

    assert cli.main(["publish-results"]) == 0

    assert runs(remote_rows(remote, "results.csv")) == runs([OLD, NEW])
    assert runs(remote_rows(remote, "night-results/results-ifbench.csv")) == runs([LAST])
    files = git(remote, "ls-tree", "-r", "--name-only", "main").split()
    assert not [name for name in files if "ratings" in name or "smoke" in name]
    head = git(remote, "rev-parse", "main")
    assert cli.main(["publish-results"]) == 0
    assert git(remote, "rev-parse", "main") == head


def test_night_rows_are_checked_before_publication(night, capsys):
    """Intent (EVAL-18): no names or paths become public through a night row."""
    live, _, remote, folder = night
    denial = ("sandbox denied write: PermissionError: [Errno 1] Operation not permitted: "
              "'/Users/someone/Library/Caches/com.apple.python'")
    write_rows(folder / "results.csv", dict(NEW, notes=denial),
               dict(LAST, notes="wrote to someone@example.com"))

    assert publish_results.publish(live) == 1

    published = remote_rows(remote, "results.csv")
    assert runs(published) == runs([OLD, NEW])
    assert "'~/Library/Caches/com.apple.python'" in published[-1]["notes"]
    out = capsys.readouterr().out
    assert "held back" in out and "email address" in out and "someone@" not in out


def test_live_row_with_private_content_is_not_published(night, capsys):
    """Intent (EVAL-18): the check covers every row before it is published."""
    live, _, remote, _ = night
    head = git(remote, "rev-parse", "main")
    write_rows(live / "results.csv", dict(NEW, notes="/Users/someone/notes.txt"))

    assert publish_results.publish(live) == 1
    assert "home folder path" in capsys.readouterr().out
    assert git(remote, "rev-parse", "main") == head


def test_night_rows_join_a_live_folder_that_is_behind(night):
    """Intent (EVAL-18): a change merged since the last publish, such as rows
    added by pull request, must not leave night rows stuck on a conflict."""
    live, peer, remote, folder = night
    write_rows(peer / "results.csv", OTHER)
    git(peer, "commit", "-am", "results added by pull request")
    git(peer, "push", "origin", "main")
    write_rows(folder / "results.csv", OLD, OTHER, NEW)

    assert publish_results.publish(live) == 0

    assert runs(remote_rows(remote, "results.csv")) == runs([OLD, OTHER, NEW])
    assert git(live, "status", "--porcelain") == ""


@pytest.mark.parametrize("name,own", [("results.csv", "night-results.csv"),
                                      ("aid-results.csv", "aid-night-results.csv")])
def test_night_folder_fast_forwards_after_its_rows_are_published(night, name, own):
    """Intent (EVAL-53): rows from night runs reach the published log and leave
    the night folder able to take a plain fast-forward."""
    live, _, remote, folder = night
    if name != "results.csv":
        write_rows(live / name, OLD)
        git(live, "add", name)
        git(live, "commit", "-m", "published aid results")
        git(live, "push", "origin", "main")
    subprocess.run(["git", "clone", str(remote), str(folder)], check=True, capture_output=True)
    denial = "sandbox denied write: Operation not permitted: '/Users/someone/.cache'"
    write_rows(folder / own, dict(NEW, notes=denial))

    assert publish_results.publish(live, name) == 0

    git(folder, "pull", "--ff-only")
    assert git(folder, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
    assert runs(remote_rows(remote, name)) == runs([OLD, NEW])
    assert not git(remote, "ls-tree", "-r", "--name-only", "main", "night-results")
