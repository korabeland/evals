"""Qwen-Code adapter: headless invocation via OpenAI-compat env vars.

Qwen-Code speaks the OpenAI client API, so pointing it at the proxy (and
therefore at Ollama) is a matter of three env vars — no config file, no
provider-entry bookkeeping like Pi needs. OPENAI_API_KEY is a dummy value:
Ollama's OpenAI-compat endpoint ignores it, but the OpenAI client refuses to
start without one set.

Qwen-Code's shell tool asks for a pseudo-terminal by default, which the eval
sandbox refuses, so no command ran at all. qwen_code_settings.json turns that
off. It is passed as the system settings file, which outranks user and
workspace settings, so the model under test cannot switch it back on and
nothing in ~/.qwen is edited. Its "$version" stops Qwen-Code from migrating,
and so rewriting, the file.
"""

from __future__ import annotations

import functools
import os
from pathlib import Path

from harnesses import run_version_command

BINARY = str(Path("~/.local/bin/qwen").expanduser())
SYSTEM_SETTINGS = Path(__file__).with_name("qwen_code_settings.json")


def command(prompt_text: str, model_entry, proxy_url: str) -> tuple[list[str], dict]:
    """Headless Qwen-Code invocation: `qwen --yolo -p PROMPT`.

    The proxy redirection happens entirely through the OPENAI_* env vars
    overlaid on os.environ, and the shell setting through
    QWEN_CODE_SYSTEM_SETTINGS_PATH; argv carries only the prompt and the flag
    that skips Qwen-Code's interactive approval prompts.
    """
    argv = [BINARY, "--yolo", "-p", prompt_text]
    env = dict(os.environ)
    env["OPENAI_BASE_URL"] = proxy_url.rstrip("/") + "/v1"
    env["OPENAI_API_KEY"] = "ollama"
    env["OPENAI_MODEL"] = model_entry.tag
    env["QWEN_CODE_SYSTEM_SETTINGS_PATH"] = str(SYSTEM_SETTINGS)
    return argv, env


@functools.cache
def version() -> str:
    return run_version_command([BINARY, "--version"])
