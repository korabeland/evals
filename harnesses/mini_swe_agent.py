"""Project-local mini-swe-agent using its text-based, bash-only model interface."""
import functools
import os
from pathlib import Path
from harnesses import resolve_binary, run_version_command

ROOT = Path(__file__).resolve().parent.parent
BINARY = str(ROOT / ".venv-mini" / "bin" / "python")
PATH_NAME = None
model_failure_exit_codes = (2,)


def command(prompt_text, model_entry, proxy_url):
    env = dict(os.environ)
    env["MSWEA_GLOBAL_CONFIG_DIR"] = str(ROOT / ".runtime" / "mini")
    env["MSWEA_SILENT_STARTUP"] = "1"
    env["MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT"] = "1"
    env["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    return [resolve_binary("mini-swe-agent", BINARY, PATH_NAME), str(ROOT / "harnesses" / "mini_entry.py"), model_entry.tag, proxy_url, prompt_text], env


@functools.cache
def version():
    argv = [resolve_binary("mini-swe-agent", BINARY, PATH_NAME), "-c", "import importlib.metadata; print(importlib.metadata.version('mini-swe-agent'))"]
    return run_version_command(argv)
