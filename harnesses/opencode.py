"""OpenCode's noninteractive JSON adapter, isolated from personal configuration."""
import functools
import hashlib
import json
import os
from pathlib import Path
from harnesses import resolve_binary, run_version_command

BINARY = "/opt/homebrew/bin/opencode"
PATH_NAME = "opencode"
RUNTIME = Path(__file__).resolve().parent.parent / ".runtime" / "opencode"


def _model_config(entry):
    return {"name": entry.tag,
            "limit": {"context": entry.context_length or 32768, "output": 8192}}


def condition(entry):
    digest = hashlib.sha256(json.dumps(_model_config(entry), sort_keys=True).encode()).hexdigest()[:16]
    return f"opencode-settings={digest};protocol=3"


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
            "models": {model_entry.tag: _model_config(model_entry)}
        }}
    })
    env["OPENCODE_DISABLE_AUTOUPDATE"] = "true"
    return [resolve_binary("opencode", BINARY, PATH_NAME), "run", "--pure", "--format", "json", "--model", "eval-proxy/" + model_entry.tag, prompt_text], env


@functools.cache
def version():
    return run_version_command([resolve_binary("opencode", BINARY, PATH_NAME), "--version"])
