"""Pinned, headless Pi adapter with a project-local provider configuration.

Personal settings, skills, extensions, prompts and sessions cannot change
an eval. The isolated provider routes only to this run's logging proxy.
"""

from __future__ import annotations

import hashlib
import functools
import json
import os
from pathlib import Path

from harnesses import run_version_command

BINARY = str(Path("~/.local/bin/pi").expanduser())

# The provider name the eval suite owns inside models.json. Everything under
# this key is ours to overwrite; everything else in the file is untouchable.
PROVIDER_NAME = "eval-proxy"

# Runtime configuration belongs to this checkout, never the personal Pi home.
AGENT_DIR = Path(__file__).resolve().parent.parent / ".runtime" / "pi"
MODELS_JSON = AGENT_DIR / "models.json"

# Tags already ensured this process — repeat cells for the same tag skip the
# models.json rewrite.
_ensured: set[tuple[str, str, str, int | None]] = set()


def prepare(entry, proxy_url: str) -> None:
    """The optional adapter prepare hook (see harnesses/__init__ contract):
    make sure the eval-proxy provider entry exists and lists this tag before
    Pi's first run of a sweep. Deduped per tag via _ensured."""
    key = (entry.tag, proxy_url, str(MODELS_JSON), entry.max_tokens)
    if key in _ensured:
        return
    ensure_provider_entry(MODELS_JSON, proxy_url, entry.tag, entry.max_tokens)
    _ensured.add(key)


def command(
    prompt_text: str, model_entry, proxy_url: str, aid: tuple[str, Path] | None = None
) -> tuple[list[str], dict]:
    """Headless Pi invocation: `pi --provider eval-proxy --model TAG -p PROMPT`.

    PI_CODING_AGENT_DIR isolates the provider and all runtime settings.
    The explicit flags are part of the condition hash.

    `aid` is the one optional exception to "every aid off": a (kind, path)
    pair from aid.stage(). A "context" aid lifts only --no-context-files (Pi
    then finds the staged AGENTS.md; --no-approve stays, and the runner checks
    that no other context file is in reach). A "skill" aid adds one explicit
    --skill path while --no-skills stays, so nothing else is discovered.
    """
    argv = [
        BINARY,
        "--provider", PROVIDER_NAME,
        "--model", model_entry.tag,
        "--no-context-files", "--no-skills", "--no-extensions", "--no-session",
        "--no-prompt-templates", "--offline", "--no-approve",
        "--tools", "read,write,edit,bash", "--thinking", "medium", "--mode", "json",
        "-p", prompt_text,
    ]
    if aid is not None:
        kind, path = aid
        if kind == "context":
            argv.remove("--no-context-files")
        elif kind == "skill":
            argv[argv.index("--no-skills") + 1:argv.index("--no-skills") + 1] = [
                "--skill", str(path),
            ]
        else:
            raise ValueError(f"unknown aid kind {kind!r}")
    env = dict(os.environ)
    env["PI_CODING_AGENT_DIR"] = str(MODELS_JSON.parent)
    env["PI_TELEMETRY"] = "0"
    return argv, env


def stray_context_files(ws: Path) -> list[Path]:
    """Context files Pi would load besides the staged aid: AGENTS.md or
    CLAUDE.md in any folder above the workspace, or in Pi's agent dir. Pi
    walks up from its working directory, so an aided context run is only
    clean when this list is empty."""
    ws = Path(ws).resolve()
    names = ("AGENTS.md", "CLAUDE.md")
    folders = [AGENT_DIR, MODELS_JSON.parent, *ws.parents]
    found = {d / n for d in folders for n in names if (d / n).is_file()}
    if (ws / "CLAUDE.md").is_file():  # AGENTS.md here is the staged aid itself
        found.add(ws / "CLAUDE.md")
    return sorted(found)


@functools.cache
def version() -> str:
    return run_version_command([BINARY, "--version"])


def ensure_provider_entry(
    models_json_path: str | Path,
    proxy_url: str,
    model_tag: str,
    max_tokens: int | None = None,
) -> None:
    """Additively merge the eval-proxy provider into a Pi models.json.

    Rules for the isolated provider file:
      - Only providers["eval-proxy"] is ever written; every other provider
        key passes through the json round-trip untouched.
      - model_tag is appended to the eval-proxy models list if absent;
        existing ids are kept and their maxTokens metadata is refreshed.
      - A missing file is created as {"providers": {"eval-proxy": ...}}.
      - Idempotent: calling twice with the same args writes the same bytes.

    Takes the path as a parameter so tests exercise this against tmp files;
    the runner passes its checkout-local runtime path.
    """
    path = Path(models_json_path)
    if path.exists():
        data = json.loads(path.read_text())
    else:
        data = {"providers": {}}
    if not isinstance(data.get("providers"), dict):
        data["providers"] = {}
    providers = data["providers"]

    # Keep whatever models list the eval-proxy entry already carries, then
    # make sure this run's tag is in it.
    existing = providers.get(PROVIDER_NAME)
    models = existing.get("models") if isinstance(existing, dict) else None
    if not isinstance(models, list):
        models = []
    model = next(
        (m for m in models if isinstance(m, dict) and m.get("id") == model_tag),
        None,
    )
    if model is None:
        model = {"id": model_tag}
        models.append(model)
    if max_tokens is None:
        model.pop("maxTokens", None)
    else:
        model["maxTokens"] = max_tokens

    providers[PROVIDER_NAME] = {
        "baseUrl": proxy_url.rstrip("/") + "/v1",
        "api": "openai-completions",
        "apiKey": "ollama",
        "compat": {
            "supportsDeveloperRole": False,
            "supportsReasoningEffort": False,
        },
        "models": models,
    }

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def condition(entry):
    argv, _ = command("", entry, "")
    settings = {"flags": argv[5:-2], "max_tokens": entry.max_tokens}
    digest = hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()[:16]
    return f"pi-settings={digest};protocol=4"
