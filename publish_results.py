"""Publish append-only results while preserving unrelated local edits."""
from __future__ import annotations

import csv
import io
import os
from pathlib import Path
import subprocess
import tempfile
from datetime import datetime, timezone

import night_results
import resultslog


def _git(repo: Path, *args: str, env=None, input=None) -> str:
    result = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args], cwd=repo, env=env, input=input,
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout if args[0] == "show" else result.stdout.rstrip("\n")


def _rows(content: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(content)))


def _append_only(before: str, current: str) -> tuple[bool, list[dict]]:
    old_reader = csv.DictReader(io.StringIO(before))
    current_reader = csv.DictReader(io.StringIO(current))
    old_header = old_reader.fieldnames or []
    current_header = current_reader.fieldnames or []
    old_rows = list(old_reader)
    current_rows = list(current_reader)
    if current_header[:len(old_header)] != old_header:
        return False, []
    if len(current_rows) < len(old_rows):
        return False, []
    preserved = [
        {column: row.get(column) for column in old_header}
        for row in current_rows[:len(old_rows)]
    ]
    if preserved != old_rows:
        return False, []
    return True, current_rows[len(old_rows):]


def committed_rows(repo: Path, ref: str) -> dict[str, list[dict]]:
    """The untyped rows of every results file committed at ref, by file name."""
    return {
        name: _rows(_git(repo, "show", f"{ref}:{name}"))
        for name in _git(repo, "ls-tree", "-r", "-z", "--name-only", ref).split("\0")
        if name.endswith(".csv") and "results" in Path(name).name
    }


def _published(repo: Path, refs: tuple[str, ...]) -> set:
    """Identities of every results row already committed at any of the refs."""
    return {
        night_results.identity(row)
        for ref in refs
        for rows in committed_rows(repo, ref).values()
        for row in rows
    }


def publish(repo: Path, results_file: str | Path = "results.csv", night: Path | None = None) -> int:
    """Publish a results file with the night folder's new rows.

    The default results.csv run also publishes the night files no job names.
    Returns nonzero when anything is refused, held back or fails.
    """
    night = night or repo.parent / "lab-nights" / "evals"
    status = _publish(repo, results_file, night)
    if Path(results_file).as_posix() == "results.csv":
        # Each runs even after a failure: a pending commit can only be pushed
        # by the run for its own file.
        for name in night_results.extra_results(repo, night):
            status = max(status, _publish(repo, name, night))
    return status


def _publish(repo: Path, results_file: str | Path, night: Path) -> int:
    """Return nonzero when publication is refused or fails, retaining results."""
    def log(message):
        print(f"publish-results: {message}", flush=True)

    try:
        relative_path = Path(results_file)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            log("failed: results path must stay inside the repository")
            return 1
        relative_path = Path(*[part for part in relative_path.parts if part not in ("", ".")])
        if not relative_path.parts:
            log("failed: results path must name a file")
            return 1
        results_name = relative_path.as_posix()
        # The scheduler reads only the exit status: a refusal must not exit 0.
        if _git(repo, "rev-parse", "--abbrev-ref", "HEAD") != "main":
            log("failed: checkout is not on main")
            return 1
        staged = _git(repo, "diff", "--cached", "--name-only", "-z").split("\0")
        if any(name and name != results_name for name in staged):
            log(f"failed: files other than {results_name} are staged")
            return 1
        # Fetch before committing: a failed fetch leaves the original index intact.
        _git(repo, "fetch", "origin", "refs/heads/main:refs/remotes/origin/main")
        remote = _git(repo, "rev-parse", "refs/remotes/origin/main")
        head = _git(repo, "rev-parse", "HEAD")
        base = _git(repo, "merge-base", head, remote)
        pending = _git(repo, "rev-list", f"{base}..{head}").splitlines()
        for commit in pending:
            parents = _git(repo, "rev-list", "--parents", "-n", "1", commit).split()
            changed = _git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", commit)
            if len(parents) != 2 or changed != results_name:
                log("failed: local main contains commits other than results-only commits")
                return 1
        path = repo / relative_path
        collected = relative_path.parent.as_posix() == night_results.EXTRA_DIR
        try:
            before = _git(repo, "show", f"HEAD:{results_name}")
        except RuntimeError:
            if results_name == "results.csv":
                raise
            before = ""
        current = path.read_text(encoding="utf-8") if path.exists() or not collected else ""
        is_append_only, added = _append_only(before, current)
        if not is_append_only:
            log(f"failed: {results_name} is not an append-only change")
            return 1
        held, incoming = [], []
        sources = night_results.night_sources(night, results_name)
        if sources:
            published = _published(repo, (head, remote))
            published.update(map(night_results.identity, _rows(current)))
            for source in sources:
                rows, reasons = night_results.new_rows(source, published)
                published.update(map(night_results.identity, rows))
                incoming += rows
                held += reasons
            for reason in held:
                log(f"failed: held back: {reason}")
            if incoming:
                # Appending to a stale log would conflict on replay, so take
                # origin/main first. Git refuses to overwrite local edits.
                if not pending and base != remote:
                    _git(repo, "read-tree", "-u", "-m", head, remote)
                    _git(repo, "update-ref", "refs/heads/main", remote, head)
                    head = base = remote
                    try:
                        before = _git(repo, "show", f"HEAD:{results_name}")
                    except RuntimeError:
                        before = ""
                for row in incoming:
                    resultslog.append(path, row)
                log(f"collected {len(incoming)} rows from the night folder")
                is_append_only, added = _append_only(before, path.read_text(encoding="utf-8"))
                if not is_append_only:
                    log(f"failed: {results_name} is not an append-only change")
                    return 1
        for number, row in enumerate(added, start=1):
            kind = night_results.private_content(row)
            if kind:
                log(f"failed: new row {number} of {results_name} holds {kind}")
                return 1
        if added:
            date = datetime.now(timezone.utc).date().isoformat()
            if results_name == "results.csv":
                message = f"chore(results): nightly {date} ({len(added)} rows)"
            else:
                message = f"chore(results): publish {results_name} {date} ({len(added)} rows)"
            # A private index isolates staged files; commit-tree bypasses hooks.
            with tempfile.TemporaryDirectory(prefix=".publish-results-", dir=repo) as tmp:
                env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
                _git(repo, "read-tree", head, env=env)
                blob = _git(repo, "hash-object", "-w", "--", results_name)
                _git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{results_name}", env=env)
                tree = _git(repo, "write-tree", env=env)
                commit = _git(repo, "commit-tree", tree, "-p", head, input=message + "\n")
                _git(repo, "update-ref", "refs/heads/main", commit, head)
                _git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{results_name}")
                head = commit
            log(f"committed {len(added)} new rows")
        elif not pending:
            log(f"skipped: {results_name} has no new rows or pending results commits")
            return 1 if held else 0
        if base != remote:
            # Rebase only results commits in a disposable clone. The live HEAD,
            # index, and all working files remain untouched on a conflict.
            with tempfile.TemporaryDirectory(prefix=".publish-results-", dir=repo) as tmp:
                scratch = Path(tmp) / "replay"
                _git(repo, "clone", "--shared", "--no-checkout", "--", str(repo), str(scratch))
                _git(scratch, "checkout", "-b", "replay", head)
                for key in ("user.name", "user.email"):
                    _git(scratch, "config", key, _git(repo, "config", "--get", key))
                try:
                    _git(scratch, "-c", "core.hooksPath=/dev/null", "rebase", "--onto", remote, base)
                except RuntimeError as error:
                    _git(scratch, "rebase", "--abort")
                    log(f"rebase aborted; live checkout unchanged; retry later: {error}")
                    return 1
                replayed = _git(scratch, "rev-parse", "HEAD")
                _git(repo, "fetch", str(scratch), "replay")
                # Git refuses overlapping dirty or untracked files. Unrelated
                # edits survive, while clean files receive remote changes.
                _git(repo, "read-tree", "-u", "-m", head, replayed)
                _git(repo, "update-ref", "refs/heads/main", replayed, head)
                log("replayed results-only commits on origin/main")
        try:
            _git(repo, "push", "origin", "HEAD:refs/heads/main")
        except RuntimeError as error:
            log(f"push failed; local results commit retained for retry: {error}")
            return 1
        log("published results to origin main")
        return 1 if held else 0
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
        log(f"failed; results retained for retry: {error}")
        return 1
