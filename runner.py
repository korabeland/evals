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

Outcome taxonomy note (binding review fix): a harness exceeding its wall-clock
cap is a MODEL failure (status=fail, failure_reason=timeout) counted against
pass rate — a hang is "the model didn't deliver", and classifying it as error
would exclude it from denominators and inflate a hang-prone model's ranking.
status=error stays reserved for genuine infra failures: binary missing,
adapter bug, grader crash.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import config
import grading
import resultslog
import workspace
from grading import Verdict
from harnesses import get_adapter
from proxy import LoggingProxy

REPO_ROOT = Path(__file__).resolve().parent
MODELS_TOML = REPO_ROOT / "models.toml"
TASKS_DIR = REPO_ROOT / "tasks"
RESULTS_PATH = REPO_ROOT / "results.csv"

# One proxy for the whole invocation: harnesses talk to 127.0.0.1:PROXY_PORT,
# the proxy forwards to PROXY_UPSTREAM (local Ollama by default).
PROXY_UPSTREAM = "http://127.0.0.1:11434"
PROXY_PORT = 11435

# Generous harness wall-clock cap, distinct from each task's grader timeout —
# a hung agent must not stall the sweep. Exceeding it is fail/timeout (see
# module docstring). Tests monkeypatch this down to seconds.
HARNESS_TIMEOUT_S = 600

MEMORY_POLL_INTERVAL_S = 2.0  # /api/ps cadence while a harness runs
MIN_DECODE_SPLIT_S = 0.1  # below this, the TTFB split is noise (see _metric_fields)
API_TIMEOUT_S = 3.0  # per-request cap on the tags/ps side-channel calls

# The one sanctioned home-directory write in the whole suite: the runner keeps
# Pi's models.json pointed at the proxy via pi.ensure_provider_entry, which is
# additive-only (only the "eval-proxy" provider key is ever touched) and
# covered by tests against tmp files. Nothing else under ~ is ever written.
PI_MODELS_JSON = Path("~/.pi/agent/models.json").expanduser()


def _fetch_json(url: str):
    with urllib.request.urlopen(url, timeout=API_TIMEOUT_S) as resp:
        return json.load(resp)


def _digest_map(upstream: str) -> dict[str, str]:
    """name -> digest from GET /api/tags, fetched once per invocation.

    Digests pin exactly which model blob produced a row (a re-pulled tag is
    a different model). An unreachable Ollama just means blank digests — it
    must never fail the sweep, because cloud-only sweeps have no local Ollama.
    """
    try:
        data = _fetch_json(upstream + "/api/tags")
        return {
            m["name"]: m.get("digest", "")
            for m in data.get("models", [])
            if isinstance(m, dict) and "name" in m
        }
    except Exception:
        return {}


def _lookup_digest(digests: dict[str, str], tag: str) -> str:
    if tag in digests:
        return digests[tag]
    # Ollama lists bare tags as "name:latest"; accept that spelling too.
    return digests.get(tag + ":latest", "")


def _memory_preflight(upstream: str, local_tags: list[str]) -> None:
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
        mem_total = int(subprocess.run(
            ["sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
            timeout=5).stdout.strip())
        budget = mem_total * 0.75
        resident = {
            m["name"]: int(m.get("size_vram") or 0)
            for m in _fetch_json(upstream + "/api/ps").get("models", [])
        }
        sizes = {
            m["name"]: int(m.get("size") or 0)
            for m in _fetch_json(upstream + "/api/tags").get("models", [])
        }
        for tag in local_tags:
            need = sizes.get(tag) or sizes.get(tag + ":latest") or 0
            # Residents that are NOT this model keep occupying the budget.
            others = sum(v for name, v in resident.items()
                         if not _tag_matches(name, tag))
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
                    file=sys.stderr)
    except Exception:
        pass


def _tag_matches(ps_name: str, tag: str) -> bool:
    """Fuzzy tag match for /api/ps rows: prefix either way, or same base name.

    Ollama's ps listing may carry a more (or less) qualified spelling of the
    tag than the registry does ("qwen3:8b" vs "qwen3:8b-q4_K_M"), so an exact
    == would silently drop memory readings.
    """
    return (
        ps_name.startswith(tag)
        or tag.startswith(ps_name)
        or ps_name.split(":")[0] == tag.split(":")[0]
    )


class _MemoryPoller:
    """Background thread tracking peak size_vram for one model during a run.

    Polls GET /api/ps every MEMORY_POLL_INTERVAL_S while the harness runs;
    stop() joins the thread and returns the peak in MB (int), or None if the
    model was never seen (e.g. Ollama unreachable, or the run never actually
    loaded the model). Local-backend runs only — cloud memory isn't ours to
    measure.
    """

    def __init__(self, upstream: str, model_tag: str, interval_s: float):
        self._upstream = upstream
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
            data = _fetch_json(self._upstream + "/api/ps")
        except Exception:
            return  # unreachable is not an error; just no reading this tick
        for m in data.get("models", []):
            if not isinstance(m, dict):
                continue
            name = m.get("name") or m.get("model") or ""
            if not _tag_matches(name, self._model_tag):
                continue
            size = m.get("size_vram")
            if isinstance(size, (int, float)):
                self._peak_bytes = max(self._peak_bytes or 0, size)


def _kill_process_group(proc: subprocess.Popen) -> None:
    """SIGKILL the harness's whole session/group, then reap it.

    start_new_session=True made proc a session leader (pgid == pid), so any
    children the agent spawned die with it — no orphan editors or shells
    left running after a timeout.
    """
    try:
        os.killpg(os.getpgid(proc.pid), 9)  # SIGKILL
    except ProcessLookupError:
        pass  # already gone
    proc.wait()


def _run_harness(argv: list[str], env: dict, ws: Path, timeout_s: float) -> tuple[str, str]:
    """Run the harness subprocess in the workspace. Returns (outcome, detail).

    outcome is "ok" (exited on its own — grading decides pass/fail),
    "timeout" (killed at the cap), or "oserror" (couldn't launch at all;
    detail names the binary path). stdout/stderr are captured to files IN
    the workspace so a failing run's post-mortem has the transcript next to
    the half-written artifacts.
    """
    stdout_path = ws / "harness_stdout.txt"
    stderr_path = ws / "harness_stderr.txt"
    with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
        try:
            proc = subprocess.Popen(
                argv,
                env=env,
                cwd=ws,
                stdout=out,
                stderr=err,
                start_new_session=True,
            )
        except OSError as exc:
            return "oserror", f"harness binary failed to launch ({argv[0]}): {exc}"
        try:
            proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            _kill_process_group(proc)
            return "timeout", ""
    return "ok", ""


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
    return round(((prompt_tokens or 0) * entry.input_price_per_mtok
                  + (completion_tokens or 0) * entry.output_price_per_mtok) / 1e6, 6)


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
) -> int:
    """Run the requested matrix slice. Called by cli.py's run subcommand.

    The keyword-only path overrides exist for tests; the CLI always uses the
    module defaults. Returns a process exit code (0 = the sweep ran; failed
    cells are rows in the log, not a nonzero exit).
    """
    models_toml = Path(models_toml) if models_toml else MODELS_TOML
    tasks_dir = Path(tasks_dir) if tasks_dir else TASKS_DIR
    results_path = Path(results_path) if results_path else RESULTS_PATH

    try:
        registry = config.load_models(models_toml)
        packs = config.discover_packs(tasks_dir)
        for name in models:
            if name not in registry:
                raise config.ConfigError(
                    f"unknown model {name!r}; valid models: {', '.join(sorted(registry))}"
                )
        if pack not in packs:
            raise config.ConfigError(
                f"unknown pack {pack!r}; valid packs: {', '.join(sorted(packs)) or '(none found)'}"
            )
        pack_info = packs[pack]
        tasks = _load_pack_tasks(pack_info, task)
    except config.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    run_id = resultslog.new_run_id()
    commit = resultslog.suite_commit()
    digests = _digest_map(PROXY_UPSTREAM)
    proxy_url = f"http://127.0.0.1:{PROXY_PORT}"
    _memory_preflight(PROXY_UPSTREAM, [
        registry[m].tag for m in models if registry[m].backend == "local"])

    cells = [
        (m, h, t, r)
        for m in models
        for h in harnesses
        for t in tasks
        for r in range(reps)
    ]

    proxy = LoggingProxy(PROXY_UPSTREAM, PROXY_PORT)
    proxy.start()
    pi_tags_ensured: set[str] = set()
    try:
        for i, (model_name, harness_name, task_obj, rep) in enumerate(cells, start=1):
            entry = registry[model_name]
            row = {
                "run_id": run_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "model_tag": entry.tag,
                "model_digest": _lookup_digest(digests, entry.tag),
                "backend_type": "local" if entry.backend == "local" else "cloud",
                "backend_name": entry.backend,
                "harness": harness_name,
                "task_pack": pack_info.id,
                "task_pack_version": pack_info.version,
                "task": task_obj.id,
                "repetition_index": rep,
                "context_length": entry.context_length,
                "temperature": entry.temperature,
                "thinking": entry.thinking,
                "suite_commit": commit,
            }
            ws = None
            try:
                adapter = get_adapter(harness_name)
                row["harness_version"] = adapter.version()

                # Pi-only glue (see PI_MODELS_JSON comment above): make sure
                # the eval-proxy provider entry exists and lists this tag,
                # once per tag per sweep. Additive-only by contract.
                if (
                    harness_name == "pi"
                    and hasattr(adapter, "ensure_provider_entry")
                    and entry.tag not in pi_tags_ensured
                ):
                    adapter.ensure_provider_entry(PI_MODELS_JSON, proxy_url, entry.tag)
                    pi_tags_ensured.add(entry.tag)

                ws = workspace.create(task_obj)
                proxy.metrics.reset()
                argv, env = adapter.command(task_obj.prompt_text, entry, proxy_url)

                poller = None
                if entry.backend == "local":
                    poller = _MemoryPoller(
                        PROXY_UPSTREAM, entry.tag, MEMORY_POLL_INTERVAL_S
                    )
                    poller.start()
                try:
                    outcome, detail = _run_harness(argv, env, ws, HARNESS_TIMEOUT_S)
                finally:
                    peak_mb = poller.stop() if poller else None

                row.update(_metric_fields(proxy.metrics.snapshot()))
                if peak_mb is not None:
                    row["peak_memory_mb"] = peak_mb
                row["cost_usd"] = _compute_cost(
                    entry, row.get("prompt_tokens"), row.get("completion_tokens"))

                if outcome == "timeout":
                    verdict = Verdict("fail", "timeout")
                elif outcome == "oserror":
                    verdict = Verdict("error", detail)
                else:
                    verdict = grading.grade(task_obj, ws)

                row["status"] = verdict.status
                row["failure_reason"] = verdict.failure_reason
                kept = workspace.cleanup(ws, verdict.status == "pass")
                if kept is not None:
                    row["notes"] = str(kept)
            except Exception as exc:
                # R12 containment: any unexpected exception is this cell's
                # problem, never the sweep's. The workspace (if one exists)
                # is kept for the post-mortem, same as a graded failure.
                row["status"] = "error"
                row["failure_reason"] = (str(exc) or type(exc).__name__)[:300]
                if ws is not None:
                    row["notes"] = str(ws)

            resultslog.append(results_path, row)
            reason = row.get("failure_reason") or ""
            print(
                f"[{i}/{len(cells)}] {model_name} x {harness_name} x "
                f"{task_obj.id} rep {rep} -> {row['status']}"
                + (f" ({reason})" if reason else "")
            )
    finally:
        proxy.stop()
    return 0
