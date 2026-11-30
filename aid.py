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
import shutil
from dataclasses import dataclass
from pathlib import Path

AIDS_DIR = Path(__file__).resolve().parent / "aids"
CONTEXT_FILE = "AGENTS.md"
SKILL_FILE = "SKILL.md"
# Staging locations inside a workspace; both are removed by `unstage`.
STAGED_CONTEXT = CONTEXT_FILE
STAGED_SKILL_DIR = ".aid-skills"


class AidError(ValueError):
    """An unknown or malformed aid name."""


@dataclass(frozen=True)
class Aid:
    name: str
    source: Path
    kind: str  # "context" or "skill"
    digest: str
    support_files: tuple[Path, ...] = ()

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
    support_files = tuple(sorted(
        (path for path in folder.iterdir() if path.is_file() and path != source),
        key=lambda path: path.name,
    ))
    digest_hash = hashlib.sha256(source.read_bytes())
    for path in support_files:
        digest_hash.update(b"\0" + path.name.encode("utf-8") + b"\0")
        digest_hash.update(path.read_bytes())
    return Aid(name=name, source=source, kind=kind, digest=digest_hash.hexdigest()[:12],
               support_files=support_files)


def stage(aid: Aid, ws: Path) -> Path:
    """Copy the aid into the workspace. Returns the path Pi should be given:
    the AGENTS.md file itself, or the skill's folder."""
    for support_file in aid.support_files:
        shutil.copyfile(support_file, ws / support_file.name)
    if aid.kind == "context":
        target = ws / STAGED_CONTEXT
        shutil.copyfile(aid.source, target)
        return target
    folder = ws / STAGED_SKILL_DIR / aid.name
    folder.mkdir(parents=True)
    shutil.copyfile(aid.source, folder / SKILL_FILE)
    return folder


def unstage(ws: Path, aid: Aid | None = None) -> None:
    """Remove every staged aid file, whether or not the agent touched it."""
    (ws / STAGED_CONTEXT).unlink(missing_ok=True)
    shutil.rmtree(ws / STAGED_SKILL_DIR, ignore_errors=True)
    if aid is not None:
        for support_file in aid.support_files:
            (ws / support_file.name).unlink(missing_ok=True)
