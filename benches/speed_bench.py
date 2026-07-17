"""Speed/memory bench (R7): prefill vs. decode tok/s and peak VRAM across a
prompt-size sweep, called directly against Ollama's native API.

This is the ONE place in the suite that logs Ollama's intrinsic nanosecond
duration fields (prompt_eval_duration / eval_duration) as prefill/decode
tok/s. Everywhere else (real harness runs, via runner.py) uses the proxy's
end-to-end wall-clock definition instead, because intrinsic timing only
exists on Ollama's native path and using it there would measure Goose and
Qwen-Code (routed via /v1) differently, silently breaking the cross-harness
comparison. A direct bench call has no harness and no cross-harness
comparison to protect, so the intrinsic fields are exactly what a "how fast
is this model/serving-stack combo" bench wants (plan's U9 rationale).

Each prompt size gets its own row (condition=f"prompt_size={n}") in the
results log with harness="direct". A transport failure (e.g. Ollama
unreachable) logs an error row for that size and the sweep moves on to the
next size — the same "one bad cell never aborts the sweep" spirit as R12,
just at bench granularity instead of matrix-cell granularity.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import datetime, timezone

import resultslog

DEFAULT_UPSTREAM = "http://127.0.0.1:11434"
DEFAULT_PROMPT_SIZES = (128, 512, 2048)

# Fixed decode length so sizes differ only in prefill cost, not in how much
# was generated — otherwise a size-2048 row generating more tokens than a
# size-128 row would confound the prefill/decode comparison.
NUM_PREDICT = 128

POST_TIMEOUT_S = 120.0
GET_TIMEOUT_S = 5.0

# A small fixed vocabulary, repeated out to roughly n words. This is a crude
# ~1-token-per-word approximation (real BPE tokenizers vary token/word
# ratios by model and language) — good enough for a monotonic prompt-size
# sweep, not for pinning an exact token budget.
_WORDS = [
    "the", "quick", "brown", "fox", "jumps", "over", "lazy", "dog",
    "local", "model", "eval", "suite", "measures", "prefill", "and",
    "decode", "speed", "across", "several", "prompt", "sizes", "on",
    "an", "apple", "silicon", "machine", "using", "ollama", "as",
    "the", "serving", "layer", "for", "every", "benchmarked", "run",
]


def _synthetic_prompt(n_tokens: int) -> str:
    words = [_WORDS[i % len(_WORDS)] for i in range(n_tokens)]
    return " ".join(words)


def _post_json(url: str, payload: dict) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=POST_TIMEOUT_S) as resp:
        return json.load(resp)


def _fetch_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=GET_TIMEOUT_S) as resp:
        return json.load(resp)


def _tag_matches(ps_name: str, tag: str) -> bool:
    """Fuzzy tag match for /api/ps rows (same idea as runner.py's matcher,
    copied locally rather than imported so benches never depend on runner)."""
    return (
        ps_name.startswith(tag)
        or tag.startswith(ps_name)
        or ps_name.split(":")[0] == tag.split(":")[0]
    )


def _peak_memory_mb(upstream: str, tag: str) -> int | None:
    """Best-effort GET /api/ps right after the call. Never raises — a memory
    reading that can't be taken doesn't invalidate a completed measurement."""
    try:
        data = _fetch_json(upstream + "/api/ps")
    except Exception:
        return None
    for m in data.get("models", []):
        if not isinstance(m, dict):
            continue
        name = m.get("name") or m.get("model") or ""
        if not _tag_matches(name, tag):
            continue
        size = m.get("size_vram")
        if isinstance(size, (int, float)):
            return int(size / (1024 * 1024))
    return None


def _speed_fields(resp: dict) -> dict:
    """Turn a native /api/generate response into results-log columns.

    Guards every duration against zero/missing so a bad or absent field
    yields a blank cell rather than a ZeroDivisionError killing the row.
    """
    fields: dict = {}
    prompt_count = resp.get("prompt_eval_count")
    eval_count = resp.get("eval_count")
    prompt_duration_ns = resp.get("prompt_eval_duration")
    eval_duration_ns = resp.get("eval_duration")
    total_duration_ns = resp.get("total_duration")

    if prompt_count is not None:
        fields["prompt_tokens"] = prompt_count
    if eval_count is not None:
        fields["completion_tokens"] = eval_count
    if prompt_count is not None and eval_count is not None:
        fields["total_tokens"] = prompt_count + eval_count
    if total_duration_ns:
        fields["wall_time_s"] = round(total_duration_ns / 1e9, 3)
    if prompt_count and prompt_duration_ns:
        fields["prefill_tokens_per_sec"] = round(
            prompt_count / (prompt_duration_ns / 1e9), 2
        )
    if eval_count and eval_duration_ns:
        fields["decode_tokens_per_sec"] = round(
            eval_count / (eval_duration_ns / 1e9), 2
        )
    return fields


def _base_row(entry, run_id: str, commit: str, condition: str) -> dict:
    return {
        "run_id": run_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model_tag": entry.tag,
        "backend_type": "local" if entry.backend == "local" else "cloud",
        "backend_name": entry.backend,
        "harness": "direct",
        "task_pack": "benches",
        "task_pack_version": "1",
        "task": "speed",
        "repetition_index": 0,
        "context_length": entry.context_length,
        "temperature": entry.temperature,
        "thinking": entry.thinking,
        "suite_commit": commit,
        "condition": condition,
    }


def run(
    entry,
    results_path,
    upstream: str = DEFAULT_UPSTREAM,
    prompt_sizes: tuple[int, ...] = DEFAULT_PROMPT_SIZES,
) -> int:
    """Run the speed/memory bench for one model across `prompt_sizes`.

    One row per size, appended as it completes. A transport exception for
    one size becomes an error row for that size only; the loop still tries
    every remaining size (bench-level echo of R12's "one bad cell never
    aborts the sweep").
    """
    run_id = resultslog.new_run_id()
    commit = resultslog.suite_commit()

    for n in prompt_sizes:
        row = _base_row(entry, run_id, commit, condition=f"prompt_size={n}")
        try:
            payload = {
                "model": entry.tag,
                "prompt": _synthetic_prompt(n),
                "stream": False,
                "options": {"num_predict": NUM_PREDICT},
            }
            resp = _post_json(upstream + "/api/generate", payload)
            row.update(_speed_fields(resp))
            row["peak_memory_mb"] = _peak_memory_mb(upstream, entry.tag)
            row["status"] = "pass"
            row["failure_reason"] = ""
        except (urllib.error.URLError, OSError, ValueError) as exc:
            row["status"] = "error"
            row["failure_reason"] = (str(exc) or type(exc).__name__)[:300]
        resultslog.append(results_path, row)

    return 0
