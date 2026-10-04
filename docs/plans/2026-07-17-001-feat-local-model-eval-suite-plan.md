---
title: "feat: Local Model Eval Suite v1"
type: feat
status: completed
date: 2026-07-17
origin: docs/brainstorms/2026-07-16-local-model-eval-suite-requirements.md
---

# feat: Local Model Eval Suite v1

This completed plan records the original v1 build. For current execution behavior, see the [ladder guide](../ladder-build.md). Current product rules live in the [requirements document](../brainstorms/2026-07-16-local-model-eval-suite-requirements.md).

## Summary

Build the eval suite as a small set of flat, plain-Python modules: a runner CLI that expands a (model × harness × task) matrix and executes runs sequentially in fresh temp-dir workspaces, a thin logging proxy in front of Ollama for harness-neutral metrics, self-contained task-packs with behavioral graders, an append-only CSV log, and an in-code report command. Delivery is a walking skeleton first — one model × Pi × the floor task, end-to-end through proxy → grader → CSV → report — then fan-out to the other harnesses, the remaining four tasks, the two direct-call benchmarks, and the Ollama Cloud backend.

---

## Problem Frame

Korab has no systematic way to decide which local model to trust as a daily driver; judgments are vibes-based and reset with every model release. The origin document resolves all product-level questions (grading, isolation, metrics, log format, task content, cloud/cost); this plan sequences the build. See Sources & References.

---

## Requirements

Traced to origin R-IDs (all carried forward; none dropped):

- R1–R2. Single CLI command runs any subset of the model × harness × task-pack matrix.
- R3. Headless runs in isolated per-run workspaces (fresh temp dir, keep-on-fail).
- R4. Pi, Qwen-Code, Goose as first-class harness adapters; adding a fourth is glue-only (directional goal).
- R5. Backend (local Ollama / Ollama Cloud / metered API) is per-model config, not a global mode.
- R6. `coding-python` pack: five specified tasks with deterministic behavioral grading.
- R7. Two direct-call benchmarks (speed/memory, tool-reasoning) through the same CLI, harness = `direct`.
- R8. Task-packs self-contained and harness-neutral; harness-specific shaping lives only in adapters.
- R9. Append-only results log with the full fixed wide schema from origin's "Results log format".
- R10–R11. Report command: comparison table, filters, shared + backend-specific columns.
- R12. Failures/errors recorded with reason; a sweep never aborts on one bad combination.
- R13. Small enough to read end-to-end; plain components over frameworks.
- R14. N repetitions per cell with per-repetition rows; report aggregates pass fractions.

**Origin flows:** F1 (run an eval sweep), F2 (decide between models — best-cell rule, local-first, tok/s tiebreak).
**Origin acceptance examples:** AE1 (covers R2, R12), AE2 (covers R5, R11), AE3 (covers R9, R10), AE4 (covers R4, R8).

---

## Scope Boundaries

Carried from origin (product scope — unchanged):

- Eval domains beyond coding — later task-packs via R8.
- Claude Code, Hermes Agent, Codex CLI as harnesses — addable later via R4.
- No web UI/dashboard; CLI report only.
- No automated model discovery/downloading.
- Not a contribution back to the reference repo; no content copied from it (unlicensed).
- Proprietary frontier via subscription-headless — deferred (harnesses expect API keys, not OAuth).
- Real-world library pack (pinned deps) — deferred until models clear the stdlib bar.

### Deferred to Follow-Up Work

- Ollama's intrinsic (`eval_duration`) speed as an optional secondary field on native-path runs — origin explicitly allows this later; never mixed into the end-to-end tok/s column.
- CSV→SQLite converter escape hatch — only if the report ever outgrows in-code aggregation.

---

## Context & Research

### Relevant Code and Patterns

Greenfield — no existing code. Conventions that apply:

- Global convention: `tests/` at root, `test_*.py`, pytest. Flat layout (confirmed: this is a personal tool, not a distributable package — no `src/`).
- Project CLAUDE.md load-bearing rules: harness-neutral task-packs, director-quality prompts, append-only log, plain-over-framework.

### Institutional Learnings

- No `docs/solutions/` yet (greenfield). The origin doc itself carries the verified findings: Ollama API field availability, harness invocation recipes from the 2026-07-17 smoke tests, and the Pi misplaced-artifact caveat that motivates filesystem-only grading.

### External References

- Origin doc verified everything external this plan relies on (Ollama endpoints, harness headless flags, Ollama Cloud API surface, reference-repo license status). No additional external research was needed.

---

## Key Technical Decisions

Plan-time choices only; product-level decisions live in origin's Key Decisions.

- **stdlib `csv` + in-code aggregation, no pandas** (user-confirmed): low-thousands of rows; keeps pass-rate math readable as code (R13) and avoids the suite's only heavyweight dependency.
- **Flat module layout, no `src/` package** (user-confirmed): single-user tool meant to be read end-to-end; modules at repo root plus `harnesses/`, `tasks/`, `benches/` subdirectories.
- **TOML for configuration and task manifests, read with stdlib `tomllib`** (Python ≥ 3.11): declarative, comment-friendly, zero-dependency. `models.toml` is the model registry (tag, backend, context length, defaults); each task directory carries a `task.toml`.
- **Proxy = stdlib `ThreadingHTTPServer` forwarding to the Ollama host**: streams bytes through untouched, parses the terminal usage payload per call, accumulates counters. Sequential execution (origin decision) means per-run attribution is just "reset counters at run start" — no request tagging.
- **Adapter interface is minimal**: an adapter turns (task prompt, workspace, model entry, proxy URL) into a subprocess invocation (argv + env + cwd). All harness-specific shaping lives here (Pi `models.json` provider entry, Qwen-Code `OPENAI_*` env vars + `--yolo`, Goose `GOOSE_*` env vars + `goose run -t`).
- **Graders are per-task subprocess scripts with a one-line JSON verdict** (`{"status": ..., "failure_reason": ...}` on stdout): keeps each grader self-contained in its task directory (R8), lets the grading engine enforce the wall-clock timeout uniformly by killing the process group, and keeps the engine ignorant of task internals.
- **Benchmarks reuse the runner spine**: invoked via the same CLI with model/backend selection, logged with `harness=direct`, no workspace needed (direct API calls, results asserted in-process).

---

## Open Questions

### Resolved During Planning

- Origin's remaining R7 question ("do the reference repo's bench scripts run as-is against the current Ollama API?") — **moot**: the repo is unlicensed, so the benches are written original anyway (origin's own license decision); they'll target the verified current API directly.
- Report library choice (origin left "plain Python or pandas" open) — stdlib, per Key Technical Decisions.

### Deferred to Implementation

- Exact TTFT/inter-token parsing per endpoint shape (native `/api/chat` NDJSON vs `/v1` SSE) — needs a live streaming session to pin down; the fallback (one blended end-to-end rate) is already sanctioned by origin.
- Peak-memory sampling cadence (`/api/ps` polling interval during a run) — tune against real runs.
- Whether the Pi adapter writes the proxy-pointing `models.json` provider entry automatically or documents a one-time manual edit — decide when touching the real file; auto-write must not clobber Korab's existing entries.
- Per-task timeout values — origin says "tuned once after first runs"; start generous (e.g. 3 min) and adjust.
- Exact assertion values in graders and mutant seeds — written at implementation with the tests that pin them.

---

## Output Structure

Scope declaration, not a constraint — adjust if implementation finds a better shape.

    cli.py                      # argparse entry: run / report subcommands
    config.py                   # models.toml + harness/pack discovery
    models.toml                 # model registry (tag, backend, params)
    runner.py                   # matrix expansion, sequential loop, R12 containment
    workspace.py                # mkdtemp isolation, seeding, keep-on-fail
    proxy.py                    # logging proxy in front of Ollama
    grading.py                  # grader subprocess engine, timeout, verdict parsing
    resultslog.py               # CSV schema, append, read
    report.py                   # in-code aggregation + table printing
    harnesses/
        __init__.py             # adapter interface + registry
        pi.py
        qwen_code.py
        goose.py
    tasks/
        coding_python/
            pack.toml           # pack id + version
            create_file/        # task.toml + prompt.md + grade.py
            implement_function/
            edit_code/          #  + seed/calc.py
            write_tests/        #  + seed/is_valid.py + mutants/
            multi_step/         #  + seed/sales.csv
    benches/
        speed_bench.py          # prefill/decode/memory across prompt sizes
        tool_bench.py           # tool-call correctness without execution
    tests/
        test_resultslog.py
        test_grading.py
        test_graders_coding_python.py
        test_workspace.py
        test_proxy.py
        test_report.py
        test_runner.py

---

## High-Level Technical Design

> *This illustrates the intended approach and is directional guidance for review, not implementation specification. The implementing agent should treat it as context, not code to reproduce.*

```mermaid
flowchart LR
    CLI[cli.py run] --> RUN[runner.py<br/>matrix → sequential runs]
    RUN --> WS[workspace.py<br/>mkdtemp + seed files]
    RUN --> AD[harness adapter<br/>pi / qwen_code / goose]
    AD -->|subprocess, cwd=workspace| H[harness process]
    H -->|base-URL / host env| PX[proxy.py]
    PX -->|forward| OL[Ollama<br/>local or ollama.com]
    RUN --> GR[grading.py<br/>run task's grade.py w/ timeout]
    GR -->|verdict JSON| RUN
    PX -->|per-run token/timing sums| RUN
    RUN -->|one row per repetition| LOG[(results.csv<br/>append-only)]
    LOG --> REP[report.py<br/>group-by, filters, table]
```

Run lifecycle (one cell repetition): create workspace → seed task inputs → reset proxy counters → invoke adapter subprocess (headless, timeout) → run grader against workspace filesystem → collect proxy metrics + `/api/ps` memory → append CSV row → delete workspace on pass, keep + log path on fail/error. Any exception inside the cell is caught, logged as `status=error`, and the loop advances (R12).

---

## Implementation Units

### Phase A — Walking skeleton (U1–U6)

One model × Pi × `create_file`, end-to-end through proxy, grader, CSV, and report. Proves the schema and metric pipeline before any volume exists.

### U1. Scaffolding, config, and CLI skeleton

**Goal:** Repo layout, model registry, pack/harness discovery, and an argparse CLI with `run`/`report` stubs.

**Requirements:** R1, R2, R5, R13

**Dependencies:** None

**Files:**
- Create: `cli.py`, `config.py`, `models.toml`, `tests/test_config.py`

**Approach:**
- `models.toml`: one table per model — `tag`, `backend` (`local`|`ollama-cloud`|`metered`), optional `host`, default `context_length`/`temperature`/`thinking`. Backend is per-model per R5.
- `config.py` loads the registry with `tomllib`, discovers packs by scanning `tasks/*/pack.toml`, and knows the harness registry (static dict → adapter module).
- CLI: `run --model TAG --harness NAME --pack ID [--task ID] [--reps N]`, `report [--pack ID] [--since DATE]`. Model/harness accept repeats for sweeps (R2).

**Test scenarios:**
- Happy path: a `models.toml` with one local and one cloud entry parses into model entries with correct backend types.
- Edge case: unknown model tag or harness name on the CLI → clear error naming valid choices, nonzero exit.
- Error path: malformed TOML → error message with the file path, not a raw traceback.

**Verification:** `python cli.py run --help` and `report --help` describe the real interface; config tests pass.

---

### U2. Results log module

**Goal:** The append-only CSV: full origin schema, atomic appends, typed reads.

**Requirements:** R9, R14

**Dependencies:** None

**Files:**
- Create: `resultslog.py`, `tests/test_resultslog.py`

**Approach:**
- Column list exactly as origin's "Results log format" table (identity/dimensions, run parameters incl. `suite_commit` and `sampling_params`, outcome, performance/cost, `condition`/`notes`). Blank cells for N/A — never a schema variant per backend.
- `append(row)` writes header if the file is new, then one row; open-append-close per row so a killed sweep loses at most the in-flight run.
- `read()` returns typed rows for the report. No mutation API exists — the append-only rule is structural (hand-fixes happen in an editor, per origin's carve-out).
- Schema evolution: when appending and the existing file's header has fewer columns than the current schema, perform a one-time header-update rewrite — write the current header and pad every old row with trailing blanks, preserving all existing values byte-for-byte. (Append-only protects *outcomes*, per the origin carve-out; the header is metadata. Appending new-schema rows under an old header is not an option: `csv.DictReader` can't name columns absent from the header, so the new fields would read as blank/garbage for new rows too.)
- `suite_commit` captured via `git rev-parse` once per invocation.

**Test scenarios:**
- Happy path: append two rows (one local with tok/s+memory, one cloud with blanks there) → file has header once, both rows read back with correct types.
- Happy path: repetition rows share dimensions but differ in `repetition_index`.
- Edge case: notes/failure_reason containing commas and quotes round-trip intact (csv quoting).
- Edge case: appending to a log whose header has fewer columns (older schema) → one-time header rewrite pads old rows with trailing blanks; every pre-existing value survives byte-for-byte, and both old and new rows read back correctly under the new schema.
- Error path: log path's parent missing → created, or a clear error — never a half-written row.

**Verification:** A sweep interrupted mid-run leaves a valid, parseable CSV.

---

### U3. Task-pack format, grading engine, and the floor task

**Goal:** The self-contained task format (R8), the grader subprocess engine with timeout and outcome taxonomy, and `create_file` as the first real task.

**Requirements:** R6 (task 1), R8, R12 taxonomy

**Dependencies:** U1

**Files:**
- Create: `grading.py`, `tasks/coding_python/pack.toml`, `tasks/coding_python/create_file/` (`task.toml`, `prompt.md`, `grade.py`), `tests/test_grading.py`, `tests/test_graders_coding_python.py`

**Approach:**
- `task.toml` declares: task id, prompt file, seed files (paths copied into the workspace), artifact path(s), timeout seconds. Harness-neutral — no harness names appear anywhere in a task directory.
- `prompt.md` is the director-quality prompt: explicit artifact contract, acceptance criteria. Never simplified to a casual ask (load-bearing origin rule).
- `grading.py` runs `grade.py` as a subprocess with the workspace path, enforces the task timeout by killing the process group, and maps outcomes: grader verdict JSON → `pass`/`fail`+reason; grader crash → `error` (a grader bug is infra, not a model failure); timeout → `fail`/`timeout`.
- `create_file/grade.py`: `output.txt` exists at workspace root AND content == `READY`; missing or misplaced → `no_artifact`.

**Execution note:** Write graders test-first against fixture workspaces (a known-good artifact, a known-bad one) — the graders are the suite's ground truth, so they get the strictest coverage.

**Test scenarios:**
- Happy path: fixture workspace with correct `output.txt` → `pass`.
- Edge case: correct content, wrong location (sibling dir — the Pi caveat) → `fail`/`no_artifact`.
- Edge case: file exists with trailing-whitespace variant of `READY` → decide and pin exact-match semantics in the test.
- Error path: grader script that raises → engine reports `error`, not `fail`.
- Error path: grader that sleeps past the timeout → process group killed, `fail`/`timeout`, no orphan process.

**Verification:** Grading engine returns the full taxonomy correctly against fixtures; `create_file` grades a hand-made workspace correctly in both directions.

---

### U4. Logging proxy

**Goal:** The harness-neutral metrics tap: forward Ollama traffic, count tokens, time calls.

**Requirements:** R9 (tokens, tok/s), origin "Isolation & metrics"

**Dependencies:** None

**Files:**
- Create: `proxy.py`, `tests/test_proxy.py`

**Approach:**
- `ThreadingHTTPServer` on a fixed local port; forwards any path to the configured upstream (local Ollama or `ollama.com`), streaming the response *body* through unmodified.
- Transport framing must be re-emitted, not echoed: Ollama streams with `Transfer-Encoding: chunked` (verified live), and `urllib`/`http.client` transparently de-chunk the body — so forwarding the upstream's headers verbatim over a decoded body makes the harness's HTTP client misparse or hang. Strip hop-by-hop headers (`Transfer-Encoding`, `Content-Length`, `Connection`) in both directions, set `Host` from the upstream URL (a copied client `Host` breaks TLS/routing toward `ollama.com`), and re-emit the decoded stream as chunked.
- Per call, record: prompt/completion tokens (native `prompt_eval_count`/`eval_count` or `/v1` `usage.*` — both verified available), wall time, time-to-first-byte of the response body (≈ TTFT for streamed calls).
- Counters live in a run-scoped accumulator; runner resets at run start and snapshots at run end (valid because execution is strictly sequential — origin decision).
- tok/s computed downstream from sums: end-to-end wall-clock definition, one formula for all harnesses; TTFT split fills prefill/decode columns when streaming, blank otherwise.

**Technical design:** *(directional)* handler → `urllib.request` to upstream with same method/body and forwarded end-to-end headers (hop-by-hop stripped, `Host` rewritten) → iterate response chunks, write through re-framed, tee-parse the final usage-bearing payload (last NDJSON line on `/api/*`; `usage` chunk on `/v1` SSE).

**Test scenarios:**
- Happy path: fake upstream (local HTTP stub) serving a native `/api/chat` NDJSON stream **with chunked transfer-encoding** (so the test exercises the real framing path, not a shortcut a real Ollama never takes) → harness-side body arrives byte-identical and both token counts accumulate.
- Happy path: same for a `/v1/chat/completions` SSE stream with a `usage` payload.
- Integration: two sequential fake calls sum into one run accumulator; reset zeroes it.
- Edge case: response with no usage fields (e.g. `/api/tags`) → forwarded fine, counters untouched.
- Error path: upstream connection refused → 502-style response to the harness, call recorded as errored; proxy thread survives.

**Verification:** `curl` through the proxy against real local Ollama returns identical output to hitting Ollama directly, and the accumulator matches the response's own token counts.

---

### U5. Workspace isolation, runner core, and the Pi adapter

**Goal:** The sequential run loop end-to-end for one cell: workspace → adapter subprocess → grader → metrics → CSV row. Pi is the first adapter.

**Requirements:** R1, R3, R12, R14; origin F1

**Dependencies:** U1, U2, U3, U4

**Files:**
- Create: `workspace.py`, `runner.py`, `harnesses/__init__.py`, `harnesses/pi.py`, `tests/test_workspace.py`, `tests/test_runner.py`

**Approach:**
- `workspace.py`: `tempfile.mkdtemp()` per run; copy the task's declared seed files in; on pass → delete; on fail/error → keep and return the path for `notes`.
- `runner.py`: expand the requested matrix slice into (model, harness, task, repetition) cells; run strictly sequentially; wrap each cell so any exception → `status=error` row + continue (R12/AE1). Harness subprocess gets its own generous timeout (distinct from the grader's) so a hung agent can't stall the sweep — exceeding it is a **model failure** (`status=fail`, `failure_reason=timeout`, per origin's taxonomy: "the model didn't deliver"), not an infra error. `error` stays reserved for genuine infra failures (binary missing, Ollama/proxy unreachable, grader bug); classifying hangs as `error` would exclude them from pass-rate denominators and inflate a hang-prone model's ranking.
- Adapter interface (in `harnesses/__init__.py`): given (prompt text, workspace dir, model entry, proxy URL) return argv + env; the runner owns subprocess execution, cwd=workspace, output captured to the workspace for post-mortems. Each adapter also exposes a version hook (shells out to its binary's `--version`, cached once per sweep) that the runner writes into the `harness_version` column — the column exists to disambiguate March-vs-June comparisons, so it must never be blank or hardcoded-stale.
- `harnesses/pi.py`: `--provider ollama --model TAG -p <prompt>`, binary resolved from `~/.hermes/node/bin`; provider `baseUrl` must point at the proxy (see deferred question on `models.json` handling).
- Runner records model_digest from `GET /api/tags` (each model entry carries a `digest` field — verified live; `/api/show` does not return one), matched by `model_tag` at run start; `peak_memory_mb` via `/api/ps` polling for local backends; and assembles the full row.

**Test scenarios:**
- Happy path: fake adapter (a script that writes the correct artifact) → runner produces a `pass` row with metrics fields populated from a stubbed accumulator, workspace deleted.
- Happy path: `--reps 3` → three rows, `repetition_index` 0..2, three fresh workspaces.
- Edge case (AE1): matrix of 2 fake harnesses where one raises → error row with reason; the other cell still runs and passes.
- Edge case: failing run → workspace kept, its path in `notes`.
- Error path: adapter subprocess exceeding the harness timeout → killed, `fail`/`timeout` row (model didn't deliver — counted against pass rate), sweep continues.
- Integration (live, not CI): real Pi × real local model × `create_file` through the real proxy → one complete CSV row with sane token counts and tok/s.

**Verification:** The live skeleton run works end-to-end; a deliberate failure keeps its workspace; nothing runs in parallel.

---

### U6. Report command

**Goal:** The comparison table that answers F2 without hand-querying.

**Requirements:** R10, R11, R14; origin F2; AE2, AE3

**Dependencies:** U2

**Files:**
- Create: `report.py`, `tests/test_report.py`

**Approach:**
- Read the whole CSV, group by (model_tag, harness) cell; compute pass rate as a fraction across repetitions and tasks (`12/15`-style plus percentage), mean tok/s, mean memory, summed `cost_usd` where present, last-run date.
- Shared columns for all rows; backend-specific columns blank where N/A (AE2). `status=error` rows are excluded from pass-rate denominators (origin: errors are not valid measurements) but surfaced in an "errors to re-run" line.
- Sort per F2: pass rate desc, tok/s desc as tiebreak; local cells flagged as the daily-driver candidates, cloud cells visible as the reference bar.
- Close-call rule (origin F2): when the top local cells are within one task's worth of pass rate (≤20 points) of each other on a single run, the report flags them as a close call and recommends re-running the contenders at N=5 (R14) before deciding — a single run cannot statistically separate close performers.
- Filters: `--pack`, `--since`/`--until`. Plain fixed-width text output.

**Test scenarios:**
- Happy path: hand-built log with two models × two harnesses → four cells with correct pass fractions and F2 ordering.
- Happy path (AE2): local + cloud rows → one table, memory blank for cloud, cost blank for subscription-flat.
- Happy path (AE3): rows spanning three weeks → one comparable view; `--since` excludes the oldest.
- Edge case: error rows excluded from denominators but counted in the re-run notice.
- Edge case: repetitions aggregate (3/5 style), never a single binary verdict per cell (R14).
- Edge case: empty or header-only log → friendly "no runs yet", exit 0.

**Verification:** Report over the skeleton's real log prints a correct one-cell table.

---

### Phase B — Full matrix (U7–U8)

### U7. Qwen-Code and Goose adapters

**Goal:** The remaining two harnesses through the identical adapter interface.

**Requirements:** R4; AE4

**Dependencies:** U5

**Files:**
- Create: `harnesses/qwen_code.py`, `harnesses/goose.py`
- Test: covered by `tests/test_runner.py` additions (adapter contract) + live smoke runs

**Approach:**
- Qwen-Code: `OPENAI_BASE_URL` → proxy `/v1`, `OPENAI_API_KEY` dummy, `OPENAI_MODEL` tag, `--yolo`, binary from `~/.hermes/node/bin`.
- Goose: `GOOSE_PROVIDER=ollama`, `GOOSE_MODEL` tag, `OLLAMA_HOST` → proxy, `goose run -t <prompt>`, binary from `/opt/homebrew/bin`.
- Any harness-specific prompt packaging happens here and only here (R8). AE4 check: adding these two must not touch `tasks/` or `grading.py` — that's the structural proof the adapter seam holds.

**Test scenarios:**
- Happy path: each adapter's argv/env assembly given a model entry and proxy URL (pure function — unit-testable without the binary); version-hook capture covered by the live smoke runs.
- Integration (live): each harness × local model × `create_file` → pass row; token counts captured via proxy on both API styles (`/v1` for Qwen-Code, native for Goose).
- Edge case: harness binary missing from expected path → `error` row with a message naming the path, not a stack trace.

**Verification:** 1 model × 3 harnesses × `create_file` sweep yields three valid rows; `tasks/` diff is empty.

---

### U8. Remaining four coding tasks

**Goal:** `implement_function`, `edit_code`, `write_tests` (mutation-graded), `multi_step` — completing the floor→ceiling ladder.

**Requirements:** R6; origin "Coding task-pack" table

**Dependencies:** U3

**Files:**
- Create: `tasks/coding_python/implement_function/`, `tasks/coding_python/edit_code/` (+ `seed/calc.py`), `tasks/coding_python/write_tests/` (+ `seed/is_valid.py`, `mutants/`), `tasks/coding_python/multi_step/` (+ `seed/sales.csv`)
- Test: `tests/test_graders_coding_python.py` extensions

**Approach:**
- Per origin's binding artifact contracts: #2 asserts `top_words` incl. tie-break→alphabetical and n>distinct; #3 asserts `divide` + `ValueError` on zero + existing ops regression; #4 runs the model's `test_is_valid.py` against the correct impl (must pass) and 3 seeded mutants (must fail each); #5 imports `stats.py`, checks both functions, and verifies `report.txt` figures match values computed from the seed CSV.
- All content original (reference repo is unlicensed — write, don't copy). Prompts director-style with explicit contracts.
- Mutants for #4 are pre-written variant files in the task dir, each dropping one check — grading swaps them in and runs the model's tests per mutant.

**Execution note:** Graders test-first: for each task, write a known-correct solution and at least one realistic wrong solution as fixtures before the grader, then make the grader separate them.

**Test scenarios (per grader, against fixture workspaces):**
- Happy path: correct solution → `pass` (for #4: a genuine test file that kills all mutants).
- `wrong_answer`: #2 solution ignoring the tie-break; #3 `divide` returning `None` on zero; #5 correct `stats.py` but stale figures in `report.txt`.
- `no_artifact`: right code at the wrong path.
- `crash`: artifact with a syntax error → `fail`/`crash`, not an engine error.
- #4 specifically: `assert True`-style test file → fails (passes on correct impl but kills no mutants); a test file that errors on the correct impl → `wrong_answer`.
- #3 specifically: `divide` correct but an existing op broken (uninvited refactor) → `fail` — the regression probe.

**Verification:** All five graders separate their good/bad fixtures; a live 1-model × 1-harness × full-pack run produces five rows with a plausible difficulty gradient.

---

### Phase C — Benchmarks and cloud (U9–U10)

### U9. Direct-call benchmarks

**Goal:** The speed/memory bench and tool-reasoning bench, original implementations, logged as `harness=direct`.

**Requirements:** R7

**Dependencies:** U1, U2, U4 (reuses proxy/API helpers where convenient)

**Files:**
- Create: `benches/speed_bench.py`, `benches/tool_bench.py`, `tests/test_benches.py`
- Modify: `cli.py`, `runner.py` (route `--harness direct` / bench selection through the same spine)

**Approach:**
- Speed bench: direct native-API calls across a prompt-size sweep; per size, log a row with `condition=prompt_size=N`, prefill/decode rates, `peak_memory_mb` from `/api/ps`. Direct native calls may use Ollama's duration fields here — this is the one place intrinsic timing is legitimate, since there's no cross-harness comparison in the `direct` lane (rationale: the bench measures the model/serving stack, not a harness).
- Tool bench: send a tool-call-eliciting prompt with a declared tool schema; grade whether the response contains a correct, well-formed tool call — nothing is executed. Pass/fail per item; this is the sub-15B floor gate from Success Criteria.
- Both respect model/backend selection like any run; no workspace involved.

**Test scenarios:**
- Happy path: tool-bench checker accepts a correct tool-call JSON (right name, right args) and rejects wrong-name, malformed-JSON, and prose-instead-of-call responses (fixtures).
- Happy path: speed bench row carries `condition` and populated prefill/decode fields.
- Error path: Ollama unreachable → `error` rows, bench continues to next condition/model.
- Edge case: model returns a tool call wrapped in markdown fences (common small-model failure) → decide and pin whether that grades pass or fail; the test documents the choice.

**Verification:** Both benches run against a real local model producing log rows the report renders sensibly.

---

### U10. Ollama Cloud backend path

**Goal:** Cloud models through the same proxy/metric pipe; `cost_usd` only on the metered path.

**Requirements:** R5, R11; origin "Cloud backends & cost"; AE2

**Dependencies:** U5

**Files:**
- Modify: `config.py`, `proxy.py`, `runner.py`, `models.toml` (a `:cloud` model entry)
- Test: additions to `tests/test_proxy.py`, `tests/test_runner.py`

**Approach:**
- A cloud model entry sets `backend = "ollama-cloud"` + host; the proxy forwards to `ollama.com` with the API key header — zero new metric mechanism (verified: same API surface).
- `peak_memory_mb` blank for cloud; tok/s network-inclusive per the end-to-end definition; `cost_usd` blank (subscription-flat).
- Metered path: config declares a per-token price table; only then is `cost_usd` computed (tokens × price). Not exercised in v1 beyond a unit test — no metered provider is configured by default.

**Test scenarios:**
- Happy path: proxy pointed at a fake "cloud" upstream requiring an auth header → header attached, tokens accumulated as usual.
- Edge case (AE2): a cloud run's row has blank memory and blank cost; report renders local + cloud in one table.
- Happy path: metered-config unit test — tokens × price table → correct `cost_usd`.
- Error path: missing API key for a cloud backend → clear error before the run starts, not mid-sweep.

**Verification:** A live Ollama Cloud model runs `create_file` end-to-end and appears in the report as the reference bar.

---

## System-Wide Impact

- **Error propagation:** every cell is wrapped: harness/infra exceptions → `status=error` row + continue; model shortfalls → `status=fail` + reason. Nothing aborts a sweep (R12). The `error`≠`fail` boundary (infra-invalid vs. model-didn't-deliver) is enforced in exactly two places — the runner wrapper and the grading engine — so it can't drift per-task.
- **State lifecycle risks:** CSV appended one atomic row per run (killed sweep loses only the in-flight run); failed workspaces accumulate deliberately (keep-on-fail) — the report's error notice reminds about re-runs; the proxy is started/stopped by the runner, with a port-in-use check at startup.
- **API surface parity:** the proxy must stay transparent on *both* Ollama API styles (native + `/v1`) since Goose and Qwen-Code route differently — U4's tests cover both shapes explicitly.
- **Integration coverage:** the cross-layer proofs live in the live smoke scenarios (U5, U7, U10) — adapter → proxy → grader → CSV; unit tests alone can't prove a real harness respects the base-URL redirection.
- **Unchanged invariants:** `tasks/` content is untouched by any harness or backend work (the R8 seam, checked structurally in U7); historical CSV rows are never rewritten by any unit.

---

## Risk Analysis & Mitigation

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| A harness silently ignores the base-URL/host override and talks to Ollama directly (metrics vanish) | Med | High | Walking skeleton verifies proxy capture per harness *early* (U5, U7); runner warns when a completed run has zero proxy-recorded calls |
| Proxy streaming passthrough subtly corrupts SSE/NDJSON (harness hangs or mis-parses) | Med | High | Body-passthrough design (parse a tee'd copy, never rewrite the payload; re-frame transport headers only per U4); chunked-upstream byte-identical assertions in U4; live `curl` check before any harness touches it |
| Model-written code hangs or forks in the grader | High | Med | Process-group kill on timeout (U3); timeout is a first-class `failure_reason` |
| `/api/ps` polling misses the true memory peak | Med | Low | Accept approximate peak (comparison metric, not a lab measurement); note cadence as a deferred tunable |
| Goose/Qwen-Code prompt packaging drifts into task content over time | Low | High | Structural rule from origin enforced by review + the U7 "empty `tasks/` diff" check; CLAUDE.md carries the rule |
| Task difficulty miscalibrated (everything passes or everything fails) | Med | Low | Origin already expects re-tuning after the first sweep; growth rule is data-driven |

---

## Phased Delivery

- **Phase A (U1–U6):** walking skeleton — one cell end-to-end, report included. After this, every later unit lands against a working pipeline with real rows to look at.
- **Phase B (U7–U8):** full 3-harness × 5-task matrix.
- **Phase C (U9–U10):** direct-call benchmarks + Ollama Cloud reference bar.

Each phase ends with a live run; the suite is usable (narrowly) from the end of Phase A onward.

---

## Documentation / Operational Notes

- Update the project CLAUDE.md "Conventions" section the moment run/test commands exist (its own standing instruction).
- Record Python ≥ 3.11 requirement (for `tomllib`) wherever setup is documented.
- The Pi `models.json` proxy entry (manual vs. automated) gets documented as part of U5's resolution of that deferred question.

---

## Sources & References

- **Origin document:** [docs/brainstorms/2026-07-16-local-model-eval-suite-requirements.md](../brainstorms/2026-07-16-local-model-eval-suite-requirements.md) — all product decisions, the log schema, the five task specs, and the verified harness/Ollama findings live there.
- Reference-in-spirit: [rasbt/local-coding-agent-evals](https://github.com/rasbt/local-coding-agent-evals) — structure inspiration only; unlicensed, no content copied.
