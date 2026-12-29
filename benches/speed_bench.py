"""Speed/memory bench: prefill vs. decode tok/s and peak VRAM across a
prompt-size sweep, called directly against Ollama's native API.

This is the ONE place in the suite that logs Ollama's intrinsic nanosecond
duration fields (prompt_eval_duration / eval_duration) as prefill/decode
tok/s. Everywhere else (real harness runs, via runner.py) uses the proxy's
end-to-end wall-clock definition instead, because intrinsic timing only
exists on Ollama's native path and using it there would measure Goose and
Qwen-Code (routed via /v1) differently, silently breaking the cross-harness
comparison. A direct bench call has no harness and no cross-harness
comparison to protect, so the intrinsic fields are exactly what a "how fast
is this model/serving-stack combo" bench wants.

Each prompt size gets its own row (condition=f"prompt_size={n}") in the
results log with harness="direct". A transport failure (e.g. Ollama
unreachable) logs an error row for that size and the sweep moves on to the
next size — the runner's "one bad cell never aborts the sweep" rule, at
bench granularity instead of matrix-cell granularity.
"""

from __future__ import annotations

import urllib.error
import sys

import config
import jobnames
import ollamaapi
import resultslog
from benches import base_row, execution_route, native_speed_fields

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


def _peak_memory_mb(upstream: str, tag: str, headers: dict) -> int | None:
    """Best-effort GET /api/ps right after the call. Never raises — a memory
    reading that can't be taken doesn't invalidate a completed measurement."""
    try:
        kwargs = {"headers": headers} if headers else {}
        data = ollamaapi.fetch_json(upstream + "/api/ps", timeout=GET_TIMEOUT_S, **kwargs)
    except Exception:
        return None
    size = ollamaapi.size_vram_for_tag(data, tag)
    if size is None:
        return None
    return int(size / (1024 * 1024))


def _speed_fields(resp: dict, entry) -> dict:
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
    fields.update(native_speed_fields(entry, resp))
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


@jobnames.running("speed")
def run(
    entry,
    results_path,
    prompt_sizes: tuple[int, ...] = DEFAULT_PROMPT_SIZES,
) -> int:
    """Run the speed/memory bench for one model across `prompt_sizes`.

    One row per size, appended as it completes. A transport exception for
    one size becomes an error row for that size only; the loop still tries
    every remaining size (the runner's "one bad cell never aborts the
    sweep" rule, at bench level).
    """
    try:
        route = execution_route(entry)
    except config.ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if route is None:
        return 0
    upstream, headers = route
    request_kwargs = {"headers": headers} if headers else {}
    run_id = resultslog.new_run_id()
    commit = resultslog.suite_commit()

    for n in prompt_sizes:
        row = base_row(entry, run_id, commit, task="speed",
                       condition=f"prompt_size={n}", route=upstream,
                       temperature=None)  # request sends no temperature
        try:
            payload = {
                "model": entry.tag,
                "prompt": _synthetic_prompt(n),
                "stream": False,
                "options": {"num_predict": NUM_PREDICT},
            }
            resp = ollamaapi.post_json(
                upstream + "/api/generate", payload, timeout=POST_TIMEOUT_S, **request_kwargs
            )
            row.update(_speed_fields(resp, entry))
            if entry.backend == "local":
                row["peak_memory_mb"] = _peak_memory_mb(upstream, entry.tag, headers)
            row["status"] = "pass"
            row["failure_reason"] = ""
        except (urllib.error.URLError, OSError, ValueError) as exc:
            row["status"] = "error"
            row["failure_reason"] = (str(exc) or type(exc).__name__)[:300]
        resultslog.append(results_path, row)

    return 0
