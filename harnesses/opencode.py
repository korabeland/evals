"""OpenCode's noninteractive JSON adapter, isolated from personal configuration."""
import functools
import json
import os
from pathlib import Path
from harnesses import run_version_command

BINARY = "/opt/homebrew/bin/opencode"
RUNTIME = Path(__file__).resolve().parent.parent / ".runtime" / "opencode"


def command(prompt_text, model_entry, proxy_url):
    env = dict(os.environ)
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
        env[key] = str(RUNTIME / key.lower())
        Path(env[key]).mkdir(parents=True, exist_ok=True)
    env["OPENCODE_CONFIG_CONTENT"] = json.dumps({
        "autoupdate": False, "share": "disabled", "snapshot": False,
        "enabled_providers": ["eval-proxy"], "permission": "allow",
        "provider": {"eval-proxy": {
            "npm": "@ai-sdk/openai-compatible", "name": "Eval proxy",
            "options": {"baseURL": proxy_url.rstrip("/") + "/v1", "apiKey": "ollama"},
            "models": {model_entry.tag: {"name": model_entry.tag,
                       "limit": {"context": model_entry.context_length or 32768, "output": 8192}}}
        }}
    })
    env["OPENCODE_DISABLE_AUTOUPDATE"] = "true"
    return [BINARY, "run", "--pure", "--format", "json", "--model", "eval-proxy/" + model_entry.tag, prompt_text], env


@functools.cache
def version():
    return run_version_command([BINARY, "--version"])
