"""Goose adapter: headless invocation via GOOSE_*/OLLAMA_HOST env vars.

Goose talks to Ollama natively (not through an OpenAI-compat shim), so
redirecting it at the proxy is just OLLAMA_HOST plus the provider/model pair
that tells Goose which backend and tag to use — no config file, no
provider-entry bookkeeping like Pi needs.
"""

from __future__ import annotations

import functools
import os
from pathlib import Path

from harnesses import resolve_binary, run_version_command

BINARY = "/opt/homebrew/bin/goose"
PATH_NAME = "goose"


def command(prompt_text: str, model_entry, proxy_url: str) -> tuple[list[str], dict]:
    """Headless Goose invocation: `goose run -t PROMPT`.

    The proxy redirection happens entirely through the GOOSE_*/OLLAMA_HOST
    env vars overlaid on os.environ.
    """
    argv = [resolve_binary("goose", BINARY, PATH_NAME), "run", "-t", prompt_text]
    env = dict(os.environ)
    env["GOOSE_PROVIDER"] = "ollama"
    env["GOOSE_MODEL"] = model_entry.tag
    # Full proxy URL (scheme + host + port). If the live smoke run shows
    # Goose wants a bare host:port instead, this is the one line to change.
    env["OLLAMA_HOST"] = proxy_url
    return argv, env


@functools.cache
def version() -> str:
    return run_version_command([resolve_binary("goose", BINARY, PATH_NAME), "--version"])
