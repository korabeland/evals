"""Pi adapter: headless invocation plus the models.json provider entry.

Pi routes model calls through providers declared in ~/.pi/agent/models.json.
To get metrics, the eval suite needs Pi talking to the logging proxy instead
of Ollama directly — so this adapter maintains a dedicated "eval-proxy"
provider entry whose baseUrl points at the proxy's OpenAI-compat /v1 path
(verified live 2026-07-17: Pi speaks openai-completions against Ollama's /v1).

Using a dedicated provider name (instead of editing the user's "ollama"
entry) keeps the merge strictly additive: ensure_provider_entry never touches
any other provider, so Korab's real config survives every sweep.
"""

from __future__ import annotations

import functools
import json
import os
from pathlib import Path

from harnesses import run_version_command

BINARY = str(Path("~/.hermes/node/bin/pi").expanduser())

# The provider name the eval suite owns inside models.json. Everything under
# this key is ours to overwrite; everything else in the file is untouchable.
PROVIDER_NAME = "eval-proxy"


def command(prompt_text: str, model_entry, proxy_url: str) -> tuple[list[str], dict]:
    """Headless Pi invocation: `pi --provider eval-proxy --model TAG -p PROMPT`.

    The env is a plain copy of os.environ — Pi needs nothing extra; the
    proxy redirection happens entirely through the models.json provider
    entry (see ensure_provider_entry), not through env vars.
    """
    argv = [
        BINARY,
        "--provider", PROVIDER_NAME,
        "--model", model_entry.tag,
        "-p", prompt_text,
    ]
    return argv, dict(os.environ)


@functools.cache
def version() -> str:
    return run_version_command([BINARY, "--version"])


def ensure_provider_entry(models_json_path: str | Path, proxy_url: str, model_tag: str) -> None:
    """Additively merge the eval-proxy provider into a Pi models.json.

    Rules (load-bearing — this touches the user's real config when the
    runner passes the real path):
      - Only providers["eval-proxy"] is ever written; every other provider
        key passes through the json round-trip untouched.
      - model_tag is appended to the eval-proxy models list if absent;
        existing ids are kept, so repeated sweeps across models accumulate
        rather than clobber.
      - A missing file is created as {"providers": {"eval-proxy": ...}}.
      - Idempotent: calling twice with the same args writes the same bytes.

    Takes the path as a parameter so tests exercise this against tmp files;
    only the runner ever passes the real ~/.pi/agent/models.json.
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
    if not any(isinstance(m, dict) and m.get("id") == model_tag for m in models):
        models.append({"id": model_tag})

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
