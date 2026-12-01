"""Optional run aids: one fixed, versioned file handed to the agent.

An aid is a file kept under aids/<name>/ in this repo: AGENTS.md (a context
file) or SKILL.md (a Pi skill). `--aid <name>` stages exactly that file in the
run's workspace before the agent starts and removes it once the agent has
finished, so graders and workspace checks never see it. The aid's name and a
short digest of its bytes go into the condition column, so aided rows can
never be mixed up with clean baselines.

Aids are written from task prompts and general practice only.
"""

from __future__ import annotations

import hashlib
import subprocess
import shutil
from dataclasses import dataclass
from pathlib import Path

AIDS_DIR = Path(__file__).resolve().parent / "aids"
CONTEXT_FILE = "AGENTS.md"
SKILL_FILE = "SKILL.md"
# Staging locations inside a workspace; both are removed by `unstage`.
STAGED_CONTEXT = CONTEXT_FILE
STAGED_SKILL_DIR = ".aid-skills"
SUPPORT_FILES = {"page-check": ("page_check.py",)}
PAGE_CHECK_PYTHON = "/opt/homebrew/Caskroom/miniforge/base/bin/python3"


class AidError(ValueError):
    """An unknown or malformed aid name."""


@dataclass(frozen=True)
class Aid:
    name: str
    kind: str  # "context" or "skill"
    digest: str
    source_bytes: bytes
    support_files: tuple[tuple[str, bytes], ...] = ()

    @property
    def condition_tag(self) -> str:
        return f"aid={self.name};aid-digest={self.digest}"


def available(aids_dir: Path = AIDS_DIR) -> list[str]:
    if not aids_dir.is_dir():
        return []
    return sorted(
        d.name
        for d in aids_dir.iterdir()
        if d.is_dir() and ((d / CONTEXT_FILE).is_file() or (d / SKILL_FILE).is_file())
    )


def resolve(name: str, aids_dir: Path = AIDS_DIR) -> Aid:
    """Look up an aid by name, or raise AidError listing the valid names."""
    valid = available(aids_dir)
    if name not in valid:
        raise AidError(
            f"unknown aid {name!r}; valid aids: {', '.join(valid) or '(none found)'}"
        )
    folder = aids_dir / name
    context, skill = folder / CONTEXT_FILE, folder / SKILL_FILE
    if context.is_file() and skill.is_file():
        raise AidError(f"aid {name!r} must hold exactly one of {CONTEXT_FILE} or {SKILL_FILE}")
    source, kind = (context, "context") if context.is_file() else (skill, "skill")
    support_paths = tuple(folder / name for name in SUPPORT_FILES.get(name, ()))
    missing_support = [path.name for path in support_paths if not path.is_file()]
    if missing_support:
        raise AidError(f"aid {name!r} is missing companion file(s): {', '.join(missing_support)}")
    source_bytes = source.read_bytes()
    support_files = tuple((path.name, path.read_bytes()) for path in support_paths)
    digest_hash = hashlib.sha256(source_bytes)
    for support_name, contents in support_files:
        digest_hash.update(b"\0" + support_name.encode("utf-8") + b"\0")
        digest_hash.update(contents)
    return Aid(name=name, kind=kind, digest=digest_hash.hexdigest()[:12],
               support_files=support_files, source_bytes=source_bytes)


def verify_page_check_runtime() -> str | None:
    try:
        check = subprocess.run(
            [
                PAGE_CHECK_PYTHON,
                "-c",
                "from playwright.sync_api import sync_playwright; "
                "p = sync_playwright().start(); b = p.chromium.launch(headless=True); "
                "b.close(); p.stop()",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"{PAGE_CHECK_PYTHON} failed its Chromium check: {error}"
    if check.returncode == 0:
        return None
    detail = check.stderr.strip() or check.stdout.strip() or f"exit status {check.returncode}"
    return f"{PAGE_CHECK_PYTHON} could not launch Chromium: {detail}"


def stage(aid: Aid, ws: Path) -> Path:
    """Copy the aid into the workspace. Returns the path Pi should be given:
    the AGENTS.md file itself, or the skill's folder."""
    for name, contents in aid.support_files:
        (ws / name).write_bytes(contents)
    if aid.kind == "context":
        target = ws / STAGED_CONTEXT
        target.write_bytes(aid.source_bytes)
        return target
    folder = ws / STAGED_SKILL_DIR / aid.name
    folder.mkdir(parents=True)
    (folder / SKILL_FILE).write_bytes(aid.source_bytes)
    return folder


def unstage(ws: Path, aid: Aid) -> None:
    """Remove every staged aid file, whether or not the agent touched it."""
    primary = (
        (ws / STAGED_CONTEXT, False)
        if aid.kind == "context"
        else (ws / STAGED_SKILL_DIR, True)
    )
    removals = [
        primary,
        *((ws / name, False) for name, _contents in aid.support_files),
    ]
    first_error = None
    for path, is_directory in removals:
        try:
            if is_directory:
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
        except FileNotFoundError:
            pass
        except OSError as error:
            if first_error is None:
                first_error = error
    if first_error is not None:
        raise first_error
