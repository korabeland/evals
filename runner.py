"""The sequential run loop: matrix expansion, one cell at a time, R12 containment.

One cell = (model, harness, task, repetition). For each cell: fresh workspace →
reset proxy counters → adapter subprocess (headless, cwd=workspace, timeout) →
grade the workspace filesystem → snapshot metrics → append one CSV row. Any
exception inside a cell becomes a status=error row and the loop advances, so a
single broken combo can never kill an overnight sweep (R12/AE1). Rows are
appended after every cell — a killed sweep keeps everything completed.

Runs are STRICTLY sequential, never parallel. That's a correctness decision,
not a simplicity one: two models contending for the GPU would make tok/s and
memory measure contention instead of the model, and sequential execution is
what makes proxy attribution trivial (every call in the window belongs to the
current run — no request tagging).

Outcome taxonomy note: model-caused timeouts count against pass rate;
excluding them would inflate a hang-prone model's ranking. A proven upstream
outage before any accepted model response is an infrastructure error even
at the agent cap. See the Grading mechanism section in
docs/brainstorms/2026-07-16-local-model-eval-suite-requirements.md.
"""

from __future__ import annotations

import json
import re
import signal
import os
import time
import subprocess
import sys
import threading
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import aid as aid_mod
import config
import grading
import ollamaapi
import resultslog
import settings as user_settings
import setup_check
import workspace
import sandboxing
from grading import Verdict
from harnesses import get_adapter
from proxy import LoggingProxy

REPO_ROOT = Path(__file__).resolve().parent
MODELS_TOML = REPO_ROOT / "models.toml"
TASKS_DIR = REPO_ROOT / "tasks"
RESULTS_PATH = resultslog.DEFAULT_PATH

# Harnesses use one localhost address; the proxy is recreated per cell so
# the selected upstream and credentials cannot redirect an active request.
PROXY_UPSTREAM = "http://127.0.0.1:11434"
PROXY_PORT = 18435

MEMORY_POLL_INTERVAL_S = 2.0  # /api/ps cadence while a harness runs
MIN_DECODE_SPLIT_S = 0.1  # below this, the TTFB split is noise (see _metric_fields)
API_TIMEOUT_S = 3.0  # per-request cap on the tags/ps side-channel calls


def _digest_map(upstream: str, headers: dict | None = None) -> dict[str, str]:
    """Model name -> digest from the Ollama model catalog.

    Digests pin exactly which model blob produced a row (a re-pulled tag is
    a different model). An unreachable Ollama just means blank digests — it
    must never fail the sweep.
    """
    try:
        data = ollamaapi.fetch_json(
            upstream + "/api/tags",
            timeout=API_TIMEOUT_S,
            **({"headers": headers} if headers else {}),
        )
        return ollamaapi.digest_map(data)
    except Exception:
        return {}


def _memory_preflight(
    upstream: str, local_tags: list[str], headers: dict | None = None
) -> None:
    """Warn when an eval model won't fit alongside already-resident models.

    This is a 48 GB unified-memory Mac and other projects keep models pinned
    in GPU (keep_alive Forever) — ~36 GB wired budget (75% of RAM, the macOS
    default when iogpu.wired_limit_mb is 0). A model that doesn't fit next to
    the pinned residents gets evicted-into / thrashed, and the resulting
    tok/s and memory rows measure the thrash, not the model. We WARN and
    keep going — never auto-unpin: the pins belong to Perian's residency
    system, and requesting a release (via its model_release.py hook, which
    stands its enforcers down for a TTL) is the operator's call.

    Disk size from /api/tags stands in for the weights' VRAM footprint
    (verified within ~1% for the nvfp4 models on this machine). Best-effort:
    any lookup failure means no warning, never a failed sweep.
    """
    try:
        mem_total = int(
            subprocess.run(
                ["sysctl", "-n", "hw.memsize"],
                capture_output=True,
                text=True,
                timeout=5,
            ).stdout.strip()
        )
        budget = mem_total * 0.75
        resident = {
            m["name"]: int(m.get("size_vram") or 0)
            for m in ollamaapi.fetch_json(
                upstream + "/api/ps",
                timeout=API_TIMEOUT_S,
                **({"headers": headers} if headers else {}),
            ).get("models", [])
        }
        sizes = {
            m["name"]: int(m.get("size") or 0)
            for m in ollamaapi.fetch_json(
                upstream + "/api/tags",
                timeout=API_TIMEOUT_S,
                **({"headers": headers} if headers else {}),
            ).get("models", [])
        }
        for tag in local_tags:
            need = sizes.get(tag) or sizes.get(tag + ":latest") or 0
            # Residents that are NOT this model keep occupying the budget.
            others = sum(
                v
                for name, v in resident.items()
                if not ollamaapi.tag_matches(name, tag)
            )
            if need and others and need + others > budget:
                print(
                    f"warning: {tag} (~{need / 1024**3:.1f} GB) + resident "
                    f"models (~{others / 1024**3:.1f} GB: "
                    f"{', '.join(sorted(resident))}) exceeds the ~"
                    f"{budget / 1024**3:.0f} GB GPU budget — expect eviction/"
                    f"thrashing; tok/s and memory rows for this model will be "
                    f"suspect. Release the pinned crew model first: `python3 "
                    f"~/.hermes/scripts/model_release.py release --requester "
                    f"evals` (enforcers stand down for the TTL, re-pin after; "
                    f"`clear` ends it early).",
                    file=sys.stderr,
                )
    except Exception:
        pass


class _MemoryPoller:
    """Background thread tracking peak size_vram for one model during a run.

    Polls GET /api/ps every MEMORY_POLL_INTERVAL_S while the harness runs;
    stop() joins the thread and returns the peak in MB (int), or None if the
    model was never seen (e.g. Ollama unreachable, or the run never actually
    loaded the model). Local-backend runs only — cloud memory isn't ours to
    measure.
    """

    def __init__(
        self,
        upstream: str,
        model_tag: str,
        interval_s: float,
        headers: dict | None = None,
    ):
        self._upstream = upstream
        self._headers = headers
        self._model_tag = model_tag
        self._interval_s = interval_s
        self._peak_bytes: float | None = None
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._loop, name="memory-poller", daemon=True
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> int | None:
        self._stop_event.set()
        self._thread.join(timeout=API_TIMEOUT_S + 2)
        if self._peak_bytes is None:
            return None
        return int(self._peak_bytes / (1024 * 1024))

    def _loop(self) -> None:
        while True:
            self._poll_once()
            if self._stop_event.wait(self._interval_s):
                return

    def _poll_once(self) -> None:
        try:
            data = ollamaapi.fetch_json(
                self._upstream + "/api/ps",
                timeout=API_TIMEOUT_S,
                **({"headers": self._headers} if self._headers else {}),
            )
        except Exception:
            return  # unreachable is not an error; just no reading this tick
        size = ollamaapi.size_vram_for_tag(data, self._model_tag)
        if size is not None:
            self._peak_bytes = max(self._peak_bytes or 0, size)


def _run_harness(
    argv: list[str],
    env: dict,
    ws: Path,
    timeout_s: float,
    model_failure_exit_codes=(),
    on_process_exit=None,
    *,
    cancel_check=None,
) -> tuple[str, str]:
    """Run the harness subprocess in the workspace. Returns (outcome, detail).

    Explicit adapter model-failure exit codes are scored failures; other
    nonzero exits retain their infrastructure reason. The caller resolves
    upstream outages separately before scoring a timeout.
    stdout/stderr are captured to files IN
    the workspace so a failing run's post-mortem has the transcript next to
    the half-written artifacts.
    """
    mini = (ws / "mini_prompt.txt").exists()
    harness_name = env.get("EVAL_HARNESS_NAME")
    process_started = time.time()

    def record_exit(proc, outcome, ended=None):
        if not mini:
            return
        events = []
        lifecycle = ws / "mini_lifecycle.jsonl"
        if lifecycle.exists():
            for line in lifecycle.read_text().splitlines():
                try:
                    events.append(json.loads(line))
                except ValueError:
                    pass  # a killed writer may leave an incomplete last line
        submitted = next((e["time"] for e in events if e["event"] == "submitted"), None)
        ended = time.time() if ended is None else ended
        (ws / "mini_process.json").write_text(
            json.dumps(
                {
                    "pid": proc.pid,
                    "started": process_started,
                    "process_exit": ended,
                    "outcome": outcome,
                    "returncode": proc.returncode,
                    "submitted": submitted,
                    "submission_to_exit_s": ended - submitted
                    if submitted is not None
                    else None,
                },
                indent=2,
            )
        )

    stdout_path = ws / "harness_stdout.txt"
    stderr_path = ws / "harness_stderr.txt"

    def record_sandbox_denials() -> None:
        lines = []
        for output_path in (stderr_path, stdout_path):
            try:
                with output_path.open(errors="replace") as stream:
                    for line in stream:
                        lines.extend(_extract_sandbox_denials(line))
            except OSError:
                continue
        if lines:
            (ws / "sandbox_denials.txt").write_text("\n".join(lines) + "\n")

    with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
        try:
            proc = subprocess.Popen(
                sandboxing.command(argv, env, ws, harness_name),
                env=env,
                cwd=ws,
                stdout=out,
                stderr=err,
                start_new_session=True,
            )
        except OSError as exc:
            return "oserror", f"harness binary failed to launch ({argv[0]}): {exc}"
        fenced_cancellation = False
        try:
            if cancel_check is None:
                proc.wait(timeout=timeout_s)
            else:
                deadline = time.monotonic() + timeout_s
                while True:
                    if proc.poll() is not None:
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        if proc.poll() is not None:
                            break
                        raise subprocess.TimeoutExpired(argv, timeout_s)
                    if cancel_check():
                        if proc.poll() is not None:
                            break
                        if deadline - time.monotonic() <= 0:
                            if proc.poll() is not None:
                                break
                            raise subprocess.TimeoutExpired(argv, timeout_s)
                        fenced_cancellation = True
                        break
                    try:
                        proc.wait(timeout=min(0.05, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        continue
            if fenced_cancellation:
                grading.kill_process_group(proc)
        except subprocess.TimeoutExpired:
            if (
                mini
                and hasattr(signal, "SIGUSR1")
                and (ws / "mini_lifecycle.jsonl").exists()
            ):
                try:
                    os.kill(proc.pid, signal.SIGUSR1)
                    time.sleep(0.05)  # let the diagnostic signal flush before SIGKILL
                except ProcessLookupError:
                    pass
            grading.kill_process_group(proc)
            ended = time.time()
            if on_process_exit is not None:
                on_process_exit("timeout")
            record_exit(proc, "timeout", ended)
            record_sandbox_denials()
            return "timeout", ""
        except KeyboardInterrupt:
            # The 2am scenario: the harness runs in its own session
            # (start_new_session=True), so a terminal Ctrl-C never reaches
            # it — without this kill, interrupting the sweep would leave a
            # model-driving agent running headless in the background.
            # Re-raise so the whole sweep stops (the cell's finally still
            # stops the memory poller, run()'s finally still stops the
            # proxy); the loop's `except Exception` deliberately lets
            # KeyboardInterrupt through.
            grading.kill_process_group(proc)
            ended = time.time()
            if on_process_exit is not None:
                on_process_exit("interrupted")
            record_exit(proc, "interrupted", ended)
            record_sandbox_denials()
            raise
    request_timeout = False
    if mini:
        lifecycle = ws / "mini_lifecycle.jsonl"
        if lifecycle.exists():
            for line in lifecycle.read_text().splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("event") == "request_timeout":
                    request_timeout = True
                    break
    ended = time.time()
    outcome = (
        "request_timeout"
        if request_timeout
        else "fenced_cancellation"
        if fenced_cancellation
        else "ok"
        if not proc.returncode
        else "nonzero_exit"
    )
    if on_process_exit is not None:
        on_process_exit(outcome)
    record_exit(proc, outcome, ended)
    record_sandbox_denials()
    if outcome != "nonzero_exit":
        return outcome, ""
    detail = f"exit code {proc.returncode}: {_read_tail(stderr_path, 250).strip()}"
    return ("crash" if proc.returncode in model_failure_exit_codes else "error"), detail


# Pi transcripts repeat the whole message-so-far in every partial event (one
# night of failed runs kept ~5.5 GB, 99.6% of it thinking deltas).
# The finished messages, tool calls/results, errors and the final result event
# carry the same information, so only these partial-event types are dropped.
PARTIAL_EVENT_TYPES = frozenset({"message_update", "tool_execution_update"})
TRANSCRIPT_TAIL_BYTES = (
    64 * 1024
)  # raw tail kept so a mid-stream crash stays diagnosable


def _read_tail(path: Path, limit: int) -> str:
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        stream.seek(max(0, size - limit))
        return stream.read(limit).decode(errors="replace")


def _sandbox_denial_notes(path: Path, limit: int = 240) -> str:
    """Keep only sandbox denial kinds and paths in result notes."""
    extracted = [line for line in path.read_text().splitlines() if line]
    if not extracted:
        return ""

    # Retain the historical bounded note size and omission summary.
    shortened = []
    for line in extracted:
        remaining_count = len(extracted) - len(shortened) - 1
        summary = f"(+{remaining_count} more denials)" if remaining_count else ""
        reserve = len(f"\n{summary}") if summary else 0
        separator = "\n" if shortened else ""
        budget = limit - len("\n".join(shortened)) - len(separator) - reserve
        if len(line) > budget:
            match = re.match(r"^(.*?:\s+)'(.*)'$", line)
            if match:
                head, denied_path = match.groups()
                available = budget - len(head) - 5
                if available >= 2:
                    left = (available + 1) // 2
                    right = available - left
                    line = f"{head}'{denied_path[:left]}...{denied_path[-right:]}'"
                else:
                    line = ""
            else:
                line = ""
        if line:
            shortened.append(line)

    omitted = len(extracted) - len(shortened)
    summary = f"(+{omitted} more denials)" if omitted else ""
    result = "\n".join(shortened)
    if summary:
        result = f"{result}\n{summary}" if result else summary
    return result[:limit]


def _extract_sandbox_denials(text: str) -> list[str]:
    """Extract denial phrases and paths from plain or JSON transcript text."""
    decoded = []

    def unescape_json_fragment(value: str) -> str:
        escapes = {
            '"': '"',
            "\\": "\\",
            "/": "/",
            "b": "\b",
            "f": "\f",
            "n": "\n",
            "r": "\r",
            "t": "\t",
        }

        def replace(match):
            escaped = match.group(1)
            if escaped.startswith("u"):
                return chr(int(escaped[1:], 16))
            return escapes[escaped]

        return re.sub(r"\\(u[0-9a-fA-F]{4}|[\"\\/bfnrt])", replace, value)

    def incomplete_json_values(line: str) -> list[str]:
        if not line.lstrip().startswith("{"):
            return []
        values = []
        index = 0
        while index < len(line):
            if line[index] != '"':
                index += 1
                continue
            index += 1
            content = []
            closed = False
            while index < len(line):
                char = line[index]
                if char == '"':
                    index += 1
                    closed = True
                    break
                if char == "\\" and index + 1 < len(line):
                    content.extend(line[index : index + 2])
                    index += 2
                else:
                    content.append(char)
                    index += 1
            values.append(unescape_json_fragment("".join(content)))
            if not closed:
                break
        return values

    for line in text.splitlines() or [text]:
        try:
            value = json.loads(line)
        except (ValueError, TypeError):
            values = incomplete_json_values(line)
            decoded.extend(values if values else [line])
            continue

        def strings(item):
            if isinstance(item, str):
                decoded.append(item)
            elif isinstance(item, dict):
                for child in item.values():
                    strings(child)
            elif isinstance(item, list):
                for child in item:
                    strings(child)

        strings(value)
    text = "\n".join(decoded)
    phrase = re.compile(
        r"(?P<prefix>PermissionError:\s*\[Errno\s+\d+\]\s*|"
        r"PermissionError:\s*|\[Errno\s+\d+\]\s*|EPERM:\s*)?"
        r"Operation not permitted",
        re.IGNORECASE,
    )
    quoted_path = re.compile(
        r"'(?P<single_path>[^'\r\n]*)'|\"(?P<double_path>[^\"\r\n]*)\""
    )
    extracted = []
    for match in phrase.finditer(text):
        # Search both sides of the phrase on this error record. This covers
        # Python errors, touch-style messages, and Node's trailing operation.
        start = text.rfind("\n", 0, match.start()) + 1
        end = text.find("\n", match.end())
        if end < 0:
            end = len(text)
        record = text[start:end]
        local_start = match.start() - start
        local_end = match.end() - start
        candidates = [
            (
                candidate.start(),
                candidate.end(),
                candidate.group("single_path") or candidate.group("double_path"),
            )
            for candidate in quoted_path.finditer(record)
        ]

        before = record[:local_start].rstrip()
        if before.endswith(":"):
            before = before[:-1].rstrip()
        before_path = before.rsplit(":", 1)[-1].strip()
        if before_path and before_path[:1] not in ("'", '"'):
            if "/" in before_path or before_path.startswith(".") or before.count(":") >= 1:
                candidates.append((local_start - len(before_path), local_start, before_path))

        after = record[local_end:]
        after_lead = after.lstrip()
        after_match = re.match(
            r"\s*[:,]?\s*(?:(?:open|write|read|unlink|rename|mkdir|stat)\s+)?(.+?)\s*$",
            after,
            re.IGNORECASE,
        )
        if after_match and after_match.group(1):
            after_path = after_match.group(1).strip()
            if after_path[:1] in ("'", '"'):
                after_path = ""
            else:
                after_path = after_path.rstrip(".,;:")
                has_path_suffix = after_lead.startswith((":", ",")) or re.match(
                    r"(?:open|write|read|unlink|rename|mkdir|stat)\s+",
                    after_lead,
                    re.IGNORECASE,
                )
                if after_path and has_path_suffix:
                    offset = local_end + after.find(after_match.group(1))
                    candidates.append((offset, offset + len(after_path), after_path))

        nearest = min(
            candidates,
            key=lambda candidate: min(
                abs(candidate[0] - local_start), abs(candidate[1] - local_end)
            ),
            default=None,
        )
        path = nearest[2] if nearest else None
        prefix = match.group("prefix") or ""
        prefix = re.sub(r"operation not permitted", "", prefix, flags=re.IGNORECASE)
        denial = f"{prefix}Operation not permitted"
        extracted.append(f"{denial}: '{path}'" if path else denial)
    return extracted


def _trim_transcript(ws: Path) -> None:
    """Shrink a kept failed run's harness_stdout.txt; never raises.

    JSON-lines output loses its partial-message events (lines that are not
    valid JSON, e.g. a line cut off by a crash, are kept) and the raw last
    64 KB is saved beside it as harness_stdout_tail.txt. Output with no
    droppable events (plain text, other formats) is left exactly as written.
    """
    path = ws / "harness_stdout.txt"
    tmp = ws / "harness_stdout.txt.trim"
    try:
        dropped = 0
        with path.open("rb") as src, tmp.open("wb") as dst:
            for line in src:
                if line.lstrip().startswith(b"{"):
                    try:
                        event = json.loads(line)
                    except ValueError:
                        event = None
                    if (
                        isinstance(event, dict)
                        and event.get("type") in PARTIAL_EVENT_TYPES
                    ):
                        dropped += 1
                        continue
                dst.write(line)
        if not dropped:
            tmp.unlink()
            return
        with path.open("rb") as src:
            src.seek(0, os.SEEK_END)
            src.seek(max(0, src.tell() - TRANSCRIPT_TAIL_BYTES))
            (ws / "harness_stdout_tail.txt").write_bytes(src.read())
        tmp.replace(path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _pi_used_tools(ws: Path) -> bool | None:
    """Only structured Pi events prove tool use; prose JSON is still text.

    Missing/malformed/incomplete transcripts are unknown, never a new failure.
    """
    path = ws / "harness_stdout.txt"
    if not path.is_file():
        return None
    completed = False
    try:
        for line in path.read_text().splitlines():
            event = json.loads(line)
            if event.get("type") == "tool_execution_start":
                return True
            message = event.get("message", {})
            if message.get("role") == "assistant" and any(
                part.get("type") == "toolCall"
                for part in message.get("content", [])
                if isinstance(part, dict)
            ):
                return True
            completed |= event.get("type") == "agent_end"
    except (ValueError, OSError, AttributeError, TypeError):
        return None
    return False if completed else None


def _metric_fields(snap: dict) -> dict:
    """Turn a proxy snapshot into results-log columns.

    If the proxy saw no model calls at all, every metric stays blank — a
    zero would look like a measurement. Otherwise: token counts are the sums
    across the run's agentic calls; wall_time_s is the summed per-call
    generation time.

    The prefill/decode split leans on the plan's sanctioned approximation:
    TTFB of a streamed response ≈ time-to-first-token ≈ prefill time. So
    prefill rate = prompt_tokens / sum(TTFBs) and decode rate =
    completion_tokens / (wall - sum(TTFBs)).

    Degenerate-split fallback (seen live on the first Ollama Cloud run):
    when responses arrive in one burst — TTFB ≈ the whole call — the split's
    decode denominator collapses toward zero and the "rate" explodes into
    the hundreds of thousands. The origin's rule for non-streamed delivery
    applies: report ONE BLENDED end-to-end rate (completion / wall) in the
    decode column and leave prefill blank. Both shapes are the same
    end-to-end wall-clock definition; the split is just unavailable.
    """
    if snap.get("calls", 0) == 0:
        return {}
    prompt = snap["prompt_tokens"]
    completion = snap["completion_tokens"]
    wall = snap["wall_time_s"]
    ttfb_sum = sum(snap.get("first_token_latencies", []))

    fields = {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
        "wall_time_s": round(wall, 3),
    }
    native_count = snap.get("ollama_eval_count", 0)
    native_duration = snap.get("ollama_eval_duration_ns", 0)
    if native_count and native_duration:
        fields["ollama_tokens_per_sec"] = round(native_count / (native_duration / 1e9), 2)
    decode_time = wall - ttfb_sum
    if decode_time >= MIN_DECODE_SPLIT_S:
        # Real streamed split: TTFB ≈ prefill, remainder ≈ decode.
        if ttfb_sum > 0:
            fields["prefill_tokens_per_sec"] = round(prompt / ttfb_sum, 2)
        fields["decode_tokens_per_sec"] = round(completion / decode_time, 2)
    elif wall > 0:
        # Burst delivery — blended end-to-end rate, no split.
        fields["decode_tokens_per_sec"] = round(completion / wall, 2)
    return fields


def _compute_cost(entry, prompt_tokens, completion_tokens):
    """cost_usd for METERED backends only — tokens × the entry's price table.

    Subscription-flat backends (local, ollama-cloud) deliberately log a
    blank: a notional dollar figure in an append-only log invites future
    misreading (origin doc, "Cloud backends & cost"). No metered provider
    is configured by default; this exists so the escape hatch is real.
    """
    if entry.backend != "metered":
        return None
    if entry.input_price_per_mtok is None or entry.output_price_per_mtok is None:
        return None
    if not prompt_tokens and not completion_tokens:
        return None
    return round(
        (
            (prompt_tokens or 0) * entry.input_price_per_mtok
            + (completion_tokens or 0) * entry.output_price_per_mtok
        )
        / 1e6,
        6,
    )


def _load_pack_tasks(pack_info, task_filter: str | None):
    """All tasks in a pack (sorted by dir name), optionally narrowed to one."""
    task_dirs = sorted(
        d for d in pack_info.path.iterdir() if (d / "task.toml").is_file()
    )
    tasks = [grading.load_task(d) for d in task_dirs]
    if task_filter is not None:
        tasks = [t for t in tasks if t.id == task_filter]
        if not tasks:
            raise config.ConfigError(
                f"task {task_filter!r} not found in pack {pack_info.id!r}"
            )
    if not tasks:
        raise config.ConfigError(f"pack {pack_info.id!r} contains no tasks")
    return tasks


def _credential_env(entry):
    if entry.api_key_env:
        return entry.api_key_env
    if entry.backend == "openrouter":
        return "OPENROUTER_API_KEY"
    if entry.backend == "nvidia":
        return "NVIDIA_API_KEY"
    if entry.backend != "local" and entry.upstream:
        return "OLLAMA_API_KEY"
    return None


def _request_headers(entry):
    key_env = _credential_env(entry)
    return {"Authorization": "Bearer " + os.environ[key_env]} if key_env else None


def _upstream_for(entry):
    if entry.upstream:
        return entry.upstream
    return {
        "openrouter": "https://openrouter.ai/api",
        "nvidia": "https://integrate.api.nvidia.com",
    }.get(entry.backend, PROXY_UPSTREAM)


def _runtime_settings(entry, upstream):
    """Resolve requested levels and identify overrides the engine ignores.

    The MLX limitation was verified with over-limit prompts on 2026-10-03.
    Model metadata and resident defaults are fetched afresh, never inferred
    from yesterday's results or from the requested registry values.
    """
    settings = {
        "context_length": None,
        "temperature": entry.temperature,
        "thinking": entry.thinking,
    }
    if entry.max_tokens is not None:
        settings["max_tokens"] = entry.max_tokens
    defaults = {}
    notes = []
    if entry.backend == "local":
        settings["sampling"] = dict(entry.sampling)
    if entry.backend != "local":
        if entry.context_length is not None:
            notes.append("context_override=not-applied:cloud-managed")
        if entry.backend != "ollama-cloud":
            return settings, defaults, notes
        if entry.thinking in ("off", "none"):
            settings["thinking"] = False
            return settings, defaults, notes
        if entry.thinking is None:
            return settings, defaults, notes
    try:
        headers = _request_headers(entry)
        info = ollamaapi.post_json(
            upstream + "/api/show",
            {"model": entry.tag},
            API_TIMEOUT_S,
            **({"headers": headers} if headers else {}),
        )
    except Exception as exc:
        if entry.thinking is not None or (
            entry.backend == "local" and entry.context_length is not None
        ):
            raise RuntimeError(
                f"{entry.tag}: requested settings cannot be confirmed: model capabilities unavailable"
            ) from exc
        notes.append("model-capabilities=unavailable")
        return settings, defaults, notes
    if entry.backend == "local":
        sampling = {}
        for line in (info.get("parameters") or "").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] in {
                "temperature",
                "top_k",
                "top_p",
                "min_p",
                "presence_penalty",
                "repeat_penalty",
            }:
                try:
                    sampling[parts[0]] = (
                        int(parts[1]) if parts[0] == "top_k" else float(parts[1])
                    )
                except ValueError:
                    continue
        sampling.update(entry.sampling)
        if entry.temperature is not None:
            sampling["temperature"] = entry.temperature
        settings["sampling"] = sampling
        if entry.temperature is None:
            settings["temperature"] = sampling.get("temperature")
    is_mlx = info.get("details", {}).get("format") == "safetensors"
    if entry.backend == "local" and is_mlx:
        effective = None
        try:
            resident = ollamaapi.fetch_json(
                upstream + "/api/ps",
                API_TIMEOUT_S,
                **({"headers": headers} if headers else {}),
            )
            effective = next(
                (
                    m.get("context_length")
                    for m in resident.get("models", [])
                    if ollamaapi.tag_matches(m.get("name", ""), entry.tag, exact=True)
                ),
                None,
            )
        except Exception:
            pass
        if effective is None:
            match = re.search(
                r"^num_ctx\s+(\d+)\s*$", info.get("parameters") or "", re.MULTILINE
            )
            effective = int(match.group(1)) if match else None
            notes.append("context_enforcement=unconfirmed:model-parameter")
        if effective is not None:
            defaults["context_length"] = effective
        if entry.context_length is not None:
            if effective != entry.context_length:
                raise RuntimeError(
                    f"{entry.tag}: MLX context {effective or 'unknown'} does not match requested {entry.context_length}"
                )
            settings["context_length"] = entry.context_length
            notes.append(
                f"context_override=not-applied:mlx-ignores-num_ctx,default={effective or 'unknown'}"
            )
    elif entry.backend == "local" and info.get("details", {}).get("format") == "gguf":
        settings["context_length"] = entry.context_length
    elif entry.backend == "local" and entry.context_length is not None:
        raise RuntimeError(
            f"{entry.tag}: requested context cannot be confirmed: unknown engine"
        )
    values = (info.get("thinking") or {}).get("values")
    if values is None:
        values = [False, True] if "thinking" in (info.get("capabilities") or []) else []
    if entry.thinking is not None:
        if entry.thinking in ("off", "none"):
            settings["thinking"] = False if False in values else None
        elif True in values and all(type(v) is bool for v in values):
            settings["thinking"] = (
                True if entry.thinking in ("on", "low", "medium", "high") else None
            )
        elif entry.thinking == "on" and True in values:
            # Mixed lists (false, true, none, minimal ... max): "on" is plain true.
            settings["thinking"] = True
        elif entry.thinking not in values:
            settings["thinking"] = None
        if settings["thinking"] is None:
            raise RuntimeError(
                f"{entry.tag}: unsupported thinking setting {entry.thinking!r}"
            )
    return settings, defaults, notes


def run(
    models: list[str],
    harnesses: list[str],
    pack: str,
    task: str | None = None,
    reps: int = 1,
    *,
    models_toml: str | Path | None = None,
    tasks_dir: str | Path | None = None,
    results_path: str | Path | None = None,
    agent_cap_s: float | None = None,
    long_time_pass: bool = False,
    long_time_limit: int | None = None,
    mini_request_timeout_s: int | None = None,
    mini_failfast_after_cancel: bool = False,
    t1_agent_timeout_s: int | None = None,
    t2_agent_timeout_s: int | None = None,
    thinking_override: str | None = None,
    keep_passing_workspaces: bool = False,
    aid: str | None = None,
    aids_dir: str | Path | None = None,
) -> int:
    """Run the requested matrix slice. Called by cli.py's run subcommand.

    The keyword-only path overrides exist for tests; the CLI always uses the
    module defaults. Returns a process exit code (0 = the sweep ran; failed
    cells are rows in the log, not a nonzero exit).
    """
    if agent_cap_s is not None and agent_cap_s <= 0:
        raise ValueError("agent_cap_s must be positive")
    models_toml = Path(models_toml) if models_toml else MODELS_TOML
    tasks_dir = Path(tasks_dir) if tasks_dir else TASKS_DIR
    if aid is not None and results_path is not None:
        print(
            "error: --results cannot be used with --aid; aided runs always write to aid-results.csv",
            file=sys.stderr,
        )
        return 1
    results_path = (
        Path(results_path)
        if results_path
        else resultslog.AID_PATH if aid else user_settings.resolve_results_path(RESULTS_PATH)
    )

    # Preflight validation, BEFORE the proxy starts and before any row is
    # written: a config typo must never become status=error rows in the
    # append-only log.
    try:
        if long_time_limit is not None:
            if type(long_time_limit) is not int or long_time_limit <= 0:
                raise config.ConfigError(
                    "--long-time-limit must be a positive integer number of seconds"
                )
            if not long_time_pass:
                raise config.ConfigError("--long-time-limit requires --long-time-pass")
        else:
            long_time_limit = 600
        for option, value in (
            ("--mini-request-timeout-s", mini_request_timeout_s),
            ("--t1-agent-timeout-s", t1_agent_timeout_s),
            ("--t2-agent-timeout-s", t2_agent_timeout_s),
        ):
            if value is not None and (type(value) is not int or value <= 0):
                raise config.ConfigError(
                    f"{option} must be a positive integer number of seconds"
                )
        if thinking_override not in (None, "on", "off"):
            raise config.ConfigError("--thinking must be on or off")
        chosen_aid = None
        if aid is not None:
            if any(name != "pi" for name in harnesses):
                raise config.ConfigError("--aid applies only when every selected harness is pi")
            try:
                chosen_aid = aid_mod.resolve(aid, Path(aids_dir) if aids_dir else aid_mod.AIDS_DIR)
            except aid_mod.AidError as e:
                raise config.ConfigError(str(e)) from None
        registry = config.load_effective_models(models_toml, user_settings.load_settings().models)
        packs = config.discover_packs(tasks_dir)
        for name in models:
            if name not in registry:
                raise config.ConfigError(
                    f"unknown model {name!r}; valid models: {', '.join(sorted(registry))}"
                )
            entry = registry[name]
            config.validate_execution(entry)
        for name in harnesses:
            if name not in config.HARNESSES:
                raise config.ConfigError(
                    f"unknown harness {name!r}; valid harnesses: "
                    f"{', '.join(sorted(config.HARNESSES))}"
                )
        if pack not in packs:
            raise config.ConfigError(
                f"unknown pack {pack!r}; valid packs: {', '.join(sorted(packs)) or '(none found)'}"
            )
        if chosen_aid is not None and chosen_aid.name == "page-check":
            if pack != "playground-build-v4":
                raise config.ConfigError("--aid page-check requires --pack playground-build-v4")
            runtime_error = aid_mod.verify_page_check_runtime()
            if runtime_error:
                raise config.ConfigError(f"page-check runtime unavailable: {runtime_error}")
        pack_info = packs[pack]
        tasks = _load_pack_tasks(pack_info, task)
        if long_time_pass:
            if pack != "coding-python-ladder" or (
                task is not None and any(not t.id.startswith("t1_") for t in tasks)
            ):
                raise config.ConfigError("--long-time-pass requires ladder T1 tasks")
            tasks = [t for t in tasks if t.id.startswith("t1_")]
            if not tasks:
                raise config.ConfigError("long-time pass found no T1 tasks")
            if agent_cap_s is not None:
                raise config.ConfigError(
                    "long-time pass cannot be combined with agent_cap_s"
                )
            if t2_agent_timeout_s is not None:
                raise config.ConfigError(
                    "--t2-agent-timeout-s cannot be used with --long-time-pass, which runs T1 only"
                )
        if (
            t1_agent_timeout_s is not None or t2_agent_timeout_s is not None
        ) and pack != "coding-python-ladder":
            raise config.ConfigError(
                "--t1-agent-timeout-s and --t2-agent-timeout-s require coding-python-ladder"
            )
        if mini_request_timeout_s is not None and any(
            name != "mini-swe-agent" for name in harnesses
        ):
            raise config.ConfigError(
                "--mini-request-timeout-s applies only when every selected harness is mini-swe-agent"
            )
        agent_timeouts = {
            t.id: (
                (t1_agent_timeout_s or long_time_limit)
                if long_time_pass and t.id.startswith("t1_")
                else t1_agent_timeout_s
                if t1_agent_timeout_s is not None and t.id.startswith("t1_")
                else t2_agent_timeout_s
                if t2_agent_timeout_s is not None and t.id.startswith("t2_")
                else min(t.agent_timeout_s, agent_cap_s)
                if agent_cap_s
                else t.agent_timeout_s
            )
            for t in _load_pack_tasks(pack_info, None)
        }
    except config.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    eligible = []
    for name in models:
        entry = registry[name]
        key_env = _credential_env(entry)
        if key_env and not os.environ.get(key_env):
            print(f"skip {name}: missing {key_env}", flush=True)
            continue
        if (
            pack == "coding-python-ladder"
            and entry.backend != "local"
            and any(t.id.startswith(("t3_", "t4_")) for t in tasks)
        ):
            print(f"skip {name}: private T3/T4 tasks are local only", flush=True)
            continue
        eligible.append(name)
    models = eligible
    if not models:
        return 0
    preflight_failures = setup_check.check_for_run(
        models=[registry[name] for name in models],
        harnesses_requested=harnesses,
        pack_id=pack_info.id,
        task_ids=[t.id for t in tasks],
        default_upstream=PROXY_UPSTREAM,
    )
    if preflight_failures:
        print(setup_check.format_checks(preflight_failures), file=sys.stderr)
        return 1
    run_id = resultslog.new_run_id()
    commit = resultslog.suite_commit()
    proxy_url = f"http://127.0.0.1:{PROXY_PORT}"
    for name in models:
        entry = registry[name]
        if entry.backend == "local":
            _memory_preflight(
                entry.upstream or PROXY_UPSTREAM, [entry.tag], _request_headers(entry)
            )

    cells = [
        (m, h, t, r)
        for m in models
        for h in harnesses
        for t in tasks
        for r in range(reps)
    ]

    proxy = LoggingProxy(PROXY_UPSTREAM, PROXY_PORT)
    proxy.start()
    try:
        for i, (model_name, harness_name, task_obj, rep) in enumerate(cells, start=1):
            entry = registry[model_name]
            runtime_entry = (
                replace(entry, thinking=thinking_override)
                if thinking_override
                else entry
            )
            request_timeout = (
                (mini_request_timeout_s or 120)
                if harness_name == "mini-swe-agent"
                else None
            )
            row = {
                "run_id": run_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "model_tag": entry.tag,
                "backend_type": entry.backend_type,
                "backend_name": entry.backend,
                "harness": harness_name,
                "task_pack": pack_info.id,
                "task_pack_version": pack_info.version,
                "task": task_obj.id,
                "repetition_index": rep,
                "suite_commit": commit,
            }
            ws = None
            try:
                adapter = get_adapter(harness_name)
                condition = getattr(adapter, "condition", None)
                row["harness_version"] = adapter.version()
                protocol = 3
                mini_retry_policy = (
                    "single-attempt-v1" if harness_name == "mini-swe-agent" else None
                )
                mini_failfast = (
                    mini_failfast_after_cancel and harness_name == "mini-swe-agent"
                )
                row["condition"] = (
                    condition(runtime_entry) if condition else f"protocol={protocol}"
                )
                if mini_retry_policy is not None:
                    row["condition"] += f";mini-retry-policy={mini_retry_policy}"
                if mini_failfast:
                    row["condition"] += ";mini-failfast-after-cancel=1"
                if long_time_pass:
                    effective_long_time_limit = t1_agent_timeout_s or long_time_limit
                    row["condition"] += (
                        f";pass=long-time-t1;agent-limit={effective_long_time_limit}"
                    )
                if request_timeout is not None:
                    row["condition"] += f";mini-request-timeout={request_timeout}"
                if pack == "coding-python-ladder":
                    t1_timeout = next(
                        timeout
                        for task_id, timeout in agent_timeouts.items()
                        if task_id.startswith("t1_")
                    )
                    t2_timeout = next(
                        timeout
                        for task_id, timeout in agent_timeouts.items()
                        if task_id.startswith("t2_")
                    )
                    row["condition"] += (
                        f";t1-agent-timeout={t1_timeout};t2-agent-timeout={t2_timeout}"
                    )
                if thinking_override is not None:
                    row["condition"] += f";thinking={thinking_override}"
                sampling_metadata = {
                    "protocol": protocol,
                    "agent_timeouts": agent_timeouts,
                    "mini_request_timeout_s": request_timeout,
                    **(
                        {"mini_retry_policy": mini_retry_policy}
                        if mini_retry_policy
                        else {}
                    ),
                    "overrides": {
                        **(
                            {"mini_request_timeout_s": mini_request_timeout_s}
                            if mini_request_timeout_s is not None
                            else {}
                        ),
                        **(
                            {"mini_failfast_after_cancel": True}
                            if mini_failfast
                            else {}
                        ),
                        **(
                            {"t1_agent_timeout_s": t1_agent_timeout_s}
                            if t1_agent_timeout_s is not None
                            else {}
                        ),
                        **(
                            {"t2_agent_timeout_s": t2_agent_timeout_s}
                            if t2_agent_timeout_s is not None
                            else {}
                        ),
                        **(
                            {"thinking": thinking_override}
                            if thinking_override is not None
                            else {}
                        ),
                    },
                    "requested": {
                        "context_length": entry.context_length,
                        "max_tokens": entry.max_tokens,
                        "temperature": entry.temperature,
                        "thinking": runtime_entry.thinking,
                    },
                    "pass": "long-time-t1" if long_time_pass else "standard",
                }
                row["sampling_params"] = json.dumps(sampling_metadata, sort_keys=True)
                upstream = _upstream_for(entry)
                headers = _request_headers(entry)
                row["model_digest"] = ollamaapi.lookup_digest(
                    _digest_map(upstream, headers)
                    if entry.backend != "nvidia"
                    else {},
                    entry.tag,
                )
                # Recreate the proxy between cells, never redirect a live request.
                proxy.stop()
                proxy = LoggingProxy(upstream, PROXY_PORT, extra_headers=headers)
                proxy.start()
                settings, defaults, setting_notes = _runtime_settings(
                    runtime_entry, upstream
                )
                proxy.request_settings = settings
                proxy.applied_settings = set()
                proxy.unsupported_settings = (
                    {"context_length"}
                    if any(
                        note.startswith("context_override=not-applied")
                        for note in setting_notes
                    )
                    else set()
                )
                proxy.native_settings = entry.backend == "local"
                proxy.reasoning_provider = entry.backend
                effective_settings = {**settings, **defaults}
                if "context_length" in proxy.unsupported_settings:
                    effective_settings["context_length"] = defaults.get(
                        "context_length"
                    )
                sampling_metadata.update(
                    route=upstream,
                    effective=effective_settings,
                    sampling_source=(
                        "registry"
                        if entry.temperature is not None or entry.sampling
                        else "unavailable"
                        if "model-capabilities=unavailable" in setting_notes
                        else "ollama-model-parameters"
                        if entry.backend == "local"
                        else "provider-defaults"
                    ),
                    unsupported=sorted(proxy.unsupported_settings),
                )
                row["sampling_params"] = json.dumps(sampling_metadata, sort_keys=True)
                if setting_notes:
                    row["condition"] += ";" + ";".join(setting_notes)
                if chosen_aid is not None:
                    row["condition"] += ";" + chosen_aid.condition_tag

                # Optional adapter hook (see the harnesses contract): setup a
                # harness needs before its first run, e.g. Pi's models.json
                # provider entry. Duck-typed — most adapters have no hook.
                prep = getattr(adapter, "prepare", None)
                if prep:
                    prep(entry, proxy_url)

                ws = workspace.create(task_obj)
                proxy.metrics.reset()
                poller = None
                poller_started = False
                aid_cleanup_needed = False
                try:
                    if harness_name == "mini-swe-agent":
                        proxy.retain_mini_evidence(ws, task_obj.prompt_text)
                    if chosen_aid is None:
                        argv, env = adapter.command(
                            task_obj.prompt_text, runtime_entry, proxy_url
                        )
                    else:
                        if chosen_aid.kind == "context" and (
                            stray := adapter.stray_context_files(ws)
                        ):
                            raise RuntimeError(
                                "aid_not_isolated: other context files in reach: "
                                + ", ".join(map(str, stray))
                            )
                        aid_cleanup_needed = True
                        staged = aid_mod.stage(chosen_aid, ws)
                        argv, env = adapter.command(
                            task_obj.prompt_text,
                            runtime_entry,
                            proxy_url,
                            aid=(chosen_aid.kind, staged),
                        )
                    run_temp = ws / "tmp"
                    run_temp.mkdir()
                    temp_vars = getattr(adapter, "TEMP_DIR_ENV_VARS", ())
                    for key in ("TMPDIR", "TEMP", "TMP", *temp_vars):
                        env[key] = str(run_temp)
                    if harness_name == "mini-swe-agent":
                        env["EVAL_MINI_REQUEST_TIMEOUT_S"] = str(request_timeout)
                    if task_obj.id == "write_tests":
                        interpreter = grading.pytest_interpreter()
                        if interpreter is None:
                            raise RuntimeError("pytest_missing: no verified interpreter")
                        env["PATH"] = (
                            str(Path(interpreter).parent)
                            + os.pathsep
                            + env.get("PATH", "")
                        )

                    if entry.backend == "local":
                        poller = _MemoryPoller(
                            upstream, entry.tag, MEMORY_POLL_INTERVAL_S, headers
                        )
                        poller.start()
                        poller_started = True
                    started = time.monotonic()
                    process_ended = []

                    def mark_process_exit(exit_outcome):
                        process_ended.append(time.monotonic())
                        if exit_outcome in ("timeout", "request_timeout", "interrupted"):
                            proxy.cancel_in_flight()

                    env["EVAL_HARNESS_NAME"] = harness_name
                    cancel_check = (
                        (
                            lambda: proxy._cancelled_generation
                            == proxy.metrics.current_generation()
                        )
                        if mini_failfast
                        else None
                    )
                    outcome, detail = _run_harness(
                        argv,
                        env,
                        ws,
                        agent_timeouts[task_obj.id],
                        getattr(adapter, "model_failure_exit_codes", ()),
                        mark_process_exit,
                        **({"cancel_check": cancel_check} if cancel_check is not None else {}),
                    )
                    if outcome in ("timeout", "request_timeout") and not process_ended:
                        proxy.cancel_in_flight()
                    if harness_name == "mini-swe-agent":
                        proxy.finish_mini_evidence()
                    ended = process_ended[0] if process_ended else time.monotonic()
                    elapsed = ended - started
                finally:
                    # First, so a cell that errors from here on still records
                    # what its requests carried.
                    if proxy.sent_temperatures:
                        seen = list(proxy.sent_temperatures)
                        sampling_metadata["sent_temperature"] = (
                            seen[0] if len(seen) == 1 else seen
                        )
                        row["sampling_params"] = json.dumps(
                            sampling_metadata, sort_keys=True
                        )
                    try:
                        peak_mb = poller.stop() if poller_started else None
                    finally:
                        if aid_cleanup_needed:
                            aid_mod.unstage(ws, chosen_aid)

                snap = proxy.metrics.snapshot()
                row.update(_metric_fields(snap))
                row["wall_time_s"] = round(elapsed, 3)
                if snap.get("calls", 0):
                    row.update(defaults)
                for key in proxy.applied_settings:
                    value = proxy.request_settings[key]
                    if key in resultslog.COLUMNS:
                        row[key] = (
                            "on"
                            if value is True
                            else "off"
                            if value is False
                            else value
                        )
                # Sending num_ctx does not prove MLX accepted it.
                if "context_length" in defaults:
                    row["context_length"] = (
                        defaults["context_length"] if snap.get("calls") else None
                    )
                distinct_max_tokens = sorted(proxy.applied_max_tokens)
                # The planned temperature is no evidence that one was sent.
                sent_settings = dict(settings)
                sent_settings.pop("temperature", None)
                if "sampling" in sent_settings:
                    sent_settings["sampling"] = {
                        k: v
                        for k, v in sent_settings["sampling"].items()
                        if k != "temperature"
                    }
                if "sent_temperature" in sampling_metadata:
                    sent_settings["temperature"] = sampling_metadata["sent_temperature"]
                applied_max_tokens_summary = None
                if distinct_max_tokens:
                    applied_max_tokens_summary = (
                        distinct_max_tokens[0]
                        if len(distinct_max_tokens) == 1
                        else distinct_max_tokens
                    )
                    sent_settings["max_tokens"] = applied_max_tokens_summary
                    sampling_metadata["applied_max_tokens"] = applied_max_tokens_summary
                    row["sampling_params"] = json.dumps(
                        sampling_metadata, sort_keys=True
                    )
                settings_evidence = {
                    "requested": {
                        "context_length": entry.context_length,
                        "max_tokens": entry.max_tokens,
                        "temperature": entry.temperature,
                        "thinking": runtime_entry.thinking,
                    },
                    "sent": sent_settings,
                    "applied": sorted(proxy.applied_settings),
                    "engine_defaults": defaults,
                    "condition": row["condition"],
                    "agent_timeout_s": agent_timeouts[task_obj.id],
                }
                if applied_max_tokens_summary is not None:
                    settings_evidence["applied_max_tokens"] = applied_max_tokens_summary
                (ws / "settings.json").write_text(
                    json.dumps(settings_evidence, indent=2)
                )
                if peak_mb is not None:
                    row["peak_memory_mb"] = peak_mb
                row["cost_usd"] = _compute_cost(
                    entry, row.get("prompt_tokens"), row.get("completion_tokens")
                )

                if snap.get("upstream_error") and (
                    harness_name == "mini-swe-agent"
                    or (not snap.get("calls") and not snap.get("model_responses"))
                ):
                    verdict = Verdict("error", snap["upstream_error"])
                elif outcome == "fenced_cancellation":
                    verdict = Verdict("fail", "fenced_cancellation")
                elif outcome == "request_timeout":
                    verdict = Verdict("fail", "request_timeout")
                elif outcome == "timeout":
                    verdict = Verdict("fail", "timeout")
                    # G1: a pack may grade what is already on disk after the
                    # time limit. No page on disk stays a plain timeout.
                    if pack_info.grade_late_timeouts and all(
                        (ws / name).is_file() for name in task_obj.artifacts
                    ):
                        verdict = grading.grade(task_obj, ws)
                        row["condition"] += ";finished_late=1"
                elif outcome == "crash":
                    verdict = Verdict("fail", "crash")
                elif outcome in ("oserror", "error"):
                    verdict = Verdict("error", detail)
                else:
                    verdict = grading.grade(task_obj, ws)
                    if (
                        verdict.status != "error"
                        and verdict.failure_reason != "timeout"
                        and harness_name == "pi"
                        and _pi_used_tools(ws) is False
                    ):
                        verdict = Verdict("fail", "no_tool_calls", verdict.duration_s)

                row["status"] = verdict.status
                row["failure_reason"] = verdict.failure_reason
                if verdict.duration_s is not None:
                    row["sampling_params"] = resultslog.with_grade_duration(
                        row.get("sampling_params"), verdict.duration_s
                    )
                sandbox_denials = ws / "sandbox_denials.txt"
                denied = (
                    _sandbox_denial_notes(sandbox_denials)
                    if sandbox_denials.exists()
                    else ""
                )
                kept = workspace.cleanup(
                    ws, verdict.status == "pass", keep_passed=keep_passing_workspaces
                )
                notes_parts = []
                if kept is not None:
                    notes_parts.append(str(kept))
                if denied:
                    notes_parts.append(f"sandbox denied write: {denied}")
                if snap.get("errored_calls"):
                    notes_parts.append(
                        f"proxy: {snap['errored_calls']} call(s) errored"
                    )
                if notes_parts:
                    row["notes"] = "; ".join(notes_parts)
            except Exception as exc:
                # R12 containment: any unexpected exception is this cell's
                # problem, never the sweep's. The workspace (if one exists)
                # is kept for the post-mortem, same as a graded failure.
                row["status"] = "error"
                row["failure_reason"] = (str(exc) or type(exc).__name__)[:300]
                if ws is not None:
                    row["notes"] = str(ws)
            finally:
                if ws is not None and ws.exists():
                    _trim_transcript(ws)

            resultslog.append(results_path, row)
            reason = row.get("failure_reason") or ""
            print(
                f"[{i}/{len(cells)}] {model_name} x {harness_name} x "
                f"{task_obj.id} rep {rep} -> {row['status']}"
                + (f" ({reason})" if reason else ""),
                # flush: stdout is block-buffered when piped, and an agent
                # monitoring an overnight sweep through a pipe would see
                # nothing until exit (verified live).
                flush=True,
            )
    finally:
        proxy.stop()
    return 0
