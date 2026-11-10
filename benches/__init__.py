"""Direct-call benchmarks (unit U9) — harness = "direct", no workspace.

speed_bench.py and tool_bench.py each expose a `run(entry, results_path, ...)`
function called by the `bench` CLI subcommand. Unlike coding-pack tasks, a
bench talks to the model API directly: there's no harness subprocess, no
temp-dir workspace, and no grading engine — the whole cell is one function
call, which is why benches are a separate CLI subcommand rather than a route
through runner.run's matrix loop.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import config

DEFAULT_UPSTREAM = "http://127.0.0.1:11434"


def execution_route(entry):
    config.validate_execution(entry)
    if entry.backend not in {"local", "ollama-cloud"}:
        raise config.ConfigError(f"model {entry.name!r}: direct benches require a native Ollama backend")
    upstream = (entry.upstream or DEFAULT_UPSTREAM).rstrip("/")
    credential_env = entry.api_key_env or (
        "OLLAMA_API_KEY" if entry.backend == "ollama-cloud" and entry.upstream else None
    )
    headers = {}
    if credential_env:
        key = os.environ.get(credential_env)
        if not key:
            print(f"skip {entry.name}: missing {credential_env}")
            return None
        headers["Authorization"] = f"Bearer {key}"
    return upstream, headers


def base_row(entry, run_id: str, commit: str, task: str, condition: str, route: str,
             temperature: float | None) -> dict:
    """The identity/dimension columns every bench row shares.

    Both benches write the same base row apart from the task value, so the
    builder lives here rather than as a copy in each module — one place to
    keep in sync with resultslog.COLUMNS.

    `temperature` is what the bench's request actually carried (None when it
    sent none), not the registry value, so the row matches what was sent.
    """
    return {
        "run_id": run_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model_tag": entry.tag,
        "backend_type": entry.backend_type,
        "backend_name": entry.backend,
        "harness": "direct",
        "task_pack": "benches",
        "task_pack_version": "1",
        "task": task,
        "repetition_index": 0,
        "context_length": entry.context_length,
        "temperature": temperature,
        "thinking": entry.thinking,
        "suite_commit": commit,
        "condition": condition,
        "sampling_params": json.dumps({"route": route}, sort_keys=True),
    }


def native_speed_fields(entry, response: dict) -> dict:
    """Return local Ollama generation speed when both native measurements exist."""
    count = response.get("eval_count")
    duration_ns = response.get("eval_duration")
    if entry.backend != "local" or not count or not duration_ns:
        return {}
    return {"ollama_tokens_per_sec": round(count / (duration_ns / 1e9), 2)}
