"""Qwen-Code adapter: headless invocation via OpenAI-compat env vars.

Qwen-Code speaks the OpenAI client API, so pointing it at the proxy (and
therefore at Ollama) is a matter of three env vars, with no provider-entry
bookkeeping like Pi needs. OPENAI_API_KEY is a dummy value:
Ollama's OpenAI-compat endpoint ignores it, but the OpenAI client refuses to
start without one set.

Qwen-Code's shell tool asks for a pseudo-terminal by default, which the eval
sandbox refuses, so no command ran at all. qwen_code_settings.json turns that
off. It is passed as the system settings file, which outranks user and
workspace settings, so the model under test cannot switch it back on. Its
"$version" stops Qwen-Code from migrating, and so rewriting, the file.

The same file turns off automatic memory. When a model's first reply calls no
tool, Qwen-Code starts a second agent to save memories, whose model calls were
counted as the run's own and which could try the task itself.

Every run gets a new, empty HOME. QWEN_HOME alone is not enough: Qwen-Code
moves ~/.qwen with it, but still reads skills from ~/.agents and variables
from ~/.env. A folder shared between runs would not do either, because memory
files a model writes in one run are loaded into the next.
"""

from __future__ import annotations

import functools
import hashlib
import os
import tempfile
from pathlib import Path

from harnesses import resolve_binary, run_version_command

BINARY = str(Path("~/.local/bin/qwen").expanduser())
PATH_NAME = "qwen"
SYSTEM_SETTINGS = Path(__file__).with_name("qwen_code_settings.json")


def condition(entry) -> str:
    """Keep rows run under different Qwen-Code settings out of one report line."""
    digest = hashlib.sha256(SYSTEM_SETTINGS.read_bytes()).hexdigest()[:16]
    return f"qwen-code-settings={digest};protocol=3"


def command(prompt_text: str, model_entry, proxy_url: str) -> tuple[list[str], dict]:
    """Headless Qwen-Code invocation: `qwen --yolo -p PROMPT`.

    The proxy redirection happens entirely through the OPENAI_* env vars
    overlaid on os.environ, and the settings through
    QWEN_CODE_SYSTEM_SETTINGS_PATH; argv carries only the prompt and the flag
    that skips Qwen-Code's interactive approval prompts.
    """
    argv = [resolve_binary("qwen-code", BINARY, PATH_NAME), "--yolo", "-p", prompt_text]
    # An exported QWEN_HOME would lead straight back to the personal folder.
    env = {k: v for k, v in os.environ.items() if not k.startswith("QWEN_")}
    env["HOME"] = tempfile.mkdtemp(prefix="eval-qwen-code-home-")
    env["OPENAI_BASE_URL"] = proxy_url.rstrip("/") + "/v1"
    env["OPENAI_API_KEY"] = "ollama"
    env["OPENAI_MODEL"] = model_entry.tag
    env["QWEN_CODE_SYSTEM_SETTINGS_PATH"] = str(SYSTEM_SETTINGS)
    return argv, env


@functools.cache
def version() -> str:
    return run_version_command([resolve_binary("qwen-code", BINARY, PATH_NAME), "--version"])
