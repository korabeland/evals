---
date: 2026-07-16
topic: local-model-eval-suite
---

# On-Device Local Model Eval Suite

## Summary

A personal CLI eval suite for benchmarking local and cloud models on coding-agent tasks through multiple headless harnesses. See the [ladder guide](../ladder-build.md) for the current adapters and task packs. Model, harness, and task-pack are independent dimensions; every run appends to a persistent log, and a built-in report command compares models, harnesses, and runs over time.

---

## Problem Frame

Korab runs small local models informally on an Apple Silicon Mac via Ollama, but has no systematic way to answer "which model should I actually use day-to-day?", "is this new release better than what I have?", or "can I trust this model on a real repo?" Judgments are vibes-based, and each new model release restarts the guesswork.

Sebastian Raschka's article and companion repo ([rasbt/local-coding-agent-evals](https://github.com/rasbt/local-coding-agent-evals)) demonstrate a practical process — small task packs run through real agent harnesses plus direct-call speed/reasoning benchmarks — but the repo is a set of fixed, coding-specific scripts with one-off CSV output. It wasn't built for adding new eval domains, tracking results across months of model releases, or treating the harness itself as an experimental variable.

A secondary motivation is learning: building the suite is itself how Korab wants to develop a feel for eval architecture and agent-harness behavior, so the system must stay small enough to read end-to-end and safe to tinker with.

---

## Key Flows

- F1. Run an eval sweep
  - **Trigger:** New model release, or wanting to (re)assess a model.
  - **Steps:** Pull the model in Ollama (or configure a cloud API entry) → invoke the runner with a chosen slice of the model × harness × task-pack matrix → each harness task executes headless in an isolated workspace and is graded → results append to the log.
  - **Outcome:** New rows in the persistent log; nothing else to bookkeep manually.
  - **Covered by:** R1, R2, R3, R5, R9, R12

- F2. Decide between models
  - **Trigger:** Wanting to pick a daily-driver model or check whether a new release displaces the incumbent.
  - **Steps:** Run the report command, compare pass rates and seconds per passing run, then apply the daily-driver decision rule below. Filter by pack or date as needed. Use repetitions (R14) for close calls.
  - **Outcome:** A defensible, numbers-backed choice of a (model, harness) pair.
  - **Covered by:** R10, R11, R14
  - **Daily-driver decision rule:** The choice is a **(model, harness) pair**. Rank individual cells; never average a model across harnesses. A model's spread across harnesses remains a secondary robustness signal. **Pass rate has a 95% Wilson interval. Seconds per passing run equals total time of scored attempts divided by passes. Failures charge their full time; zero-pass cells have no finite value.** Sort by pass rate, then lower seconds per passing run. Show both axes separately; decode tok/s is diagnostic. Never pool coding-python v1 with v2. The [ladder guide](../ladder-build.md) defines measurement identity and timing compatibility. The pick is **local-first**: only local cells compete for the daily-driver slot; cloud cells remain reference options. **Close-call trigger:** when the top comparable local cells are within 20 percentage points, re-run the contenders at N=5 (R14) before deciding.

For repetition coverage and error replacement, see the [ladder guide](../ladder-build.md).

---

## Requirements

**Eval execution**

- R1. A single CLI command runs a task-pack against a chosen (model, harness) combination.
- R2. Any subset of the model × harness × task-pack matrix can be run — one model on one harness on one task is as valid as a full sweep. A full sweep is a choice, never the only mode.
- R3. Harness runs are headless/non-interactive, and each coding task executes in an isolated workspace so runs can't contaminate each other or the host project.
- R4. v1 supports three harnesses: Pi, Qwen-Code, and Goose. The harness is a first-class configurable dimension — adding a fourth harness later should mainly mean writing new harness-specific glue, not reworking the runner or task-packs. This is a directional design goal, not a hard v1 acceptance test; proving a zero-touch plugin interface up front is exactly the framework-building R13 warns against. **VALIDATED 2026-08-08:** Claude Code was added as a fourth harness and the bet held — one new adapter module, one `config.HARNESSES` entry, and a small proxy change to recognise Anthropic's `input_tokens`/`output_tokens` field names. No runner or task-pack rework. The proxy change is the one seam worth noting: a harness speaking an unrecognised usage dialect runs fine but records **no metrics at all**, so "new API shape" means "teach the proxy" before the harness is trustworthy.
- R5. Models can be served locally (Ollama) or by a cloud API; which backend a model uses is part of that model's configuration, not a global mode.
- R14. The runner supports N repetitions per (model, harness, task) cell (default 1). Each repetition logs its own record with a repetition index, and the report aggregates pass rate across repetitions (e.g., 3/5 trials) rather than implying a single binary verdict per cell — five single-run pass/fail tasks cannot statistically separate close models.

**Task content (v1)**

- R6. A coding task-pack of five small tasks modeled on (but not copied from — see license note in Dependencies) the reference repo's agent-problem-pack, each with deterministic pass/fail grading. The concrete v1 five are specified in the "Coding task-pack (`coding-python`, v1)" section below.
- R7. Two direct-call benchmarks (no harness involved), original implementations of the reference repo's concepts (see license note in Dependencies): a speed/memory bench (prefill speed, decode tokens/sec, memory use across prompt sizes) and a tool-reasoning bench (does the model return a correct tool call without executing it). Benchmarks are invoked through the same runner CLI and model/backend selection as task-packs, but with no harness dimension — they call the model API directly.
- R8. Task-packs are self-contained units (task definitions + grading logic together) so a new eval domain — general reasoning, assistant tasks — can be added later without touching the runner. Task definitions are harness-neutral: any harness-specific prompt shaping (e.g., packaging a task for Goose's non-interactive mode) is owned by that harness's adapter, never written into the task-pack — otherwise the cross-harness comparison the suite exists for is contaminated.

**Results and reporting**

- R9. Every run appends a persistent record with execution identity, outcome, tokens used, and timing. See "Results log format" for the schema owner and compatibility rules. Version fields matter because harness updates and task edits shift pass rates independently of models.
- R10. A report command reads the log and applies F2's comparison rule without hand-querying. The report supports optional filtering by task-pack and date range. A view command draws the same scores, under the same grouping rule, as a page that opens in the browser.
- R11. Local and cloud comparisons use F2's shared axes, with available memory and historical cost measurements alongside. See "Cloud backends & cost" for cost interpretation.
- R12. A task failure or infrastructure error records its distinct status and reason, and the sweep continues. See "Outcome taxonomy" below. One bad combination never aborts the rest of the matrix.

**Learning and tinkerability**

- R13. The suite stays small enough to read end-to-end. Prefer fewer, plainer components over frameworks — tinkering with it is a primary use case, not an afterthought.

---

## Results log format

Resolved 2026-07-17 (grilling session). Settles the R9 storage-format question.

**Format decisions**

- **Append-only CSV files**, not SQLite. Each result stream uses one file. A full sweep is ≈ 10 models × 3 harnesses × 5 tasks ≈ 150 rows; months of releases plus N=5 re-runs stay in the low thousands, so storage performance is a non-issue. CSV wins on raw readability and hand-correctability — you can `cat`/grep/eyeball the log and confirm the runner did what you think, which matters most early when the runner isn't yet trusted. Controlled Pi aid runs use a separate file; see the [aid guide](../aids.md).
- **Aggregation lives in code, not in the storage layer.** The report reads the whole log into memory each run (plain Python or pandas) and computes group-bys, filters, and pass-rate fractions itself. This is what makes CSV sufficient and keeps "how pass rate is computed across repetitions" visible as readable code (R13). Reversible: if the report ever outgrows in-code aggregation, a ~15-line CSV→SQLite converter is the escape hatch — but the format is sticky in practice because the append-only rule means a migration must carry every historical row faithfully, so this is decided now rather than deferred.
- **Append-only, with one carve-out.** Never edit a row to change a *legitimate outcome* — that's the integrity rule the append-only design exists for. Hand-fixing a *demonstrably wrong* row (one a config bug or misconfiguration wrote) is allowed and expected; leaving known-bad rows in place would poison the raw view that CSV was chosen to preserve.
- **Fixed wide schema, blank cells for N/A** — not a long/tidy `(run, metric, value)` layout, not per-row schema versioning. Keeps one run = one readable line. Backend-specific columns (cloud `cost_usd`; local `*_tokens_per_sec`, `peak_memory_mb`) exist from day one and are simply blank on the inapplicable side (matches AE2). New metrics later = add a column; old rows read as blank for it — a cost paid maybe twice a year, deliberately preferred over extensibility machinery the suite doesn't need (R13).

**Schema owner:** [resultslog.py](../../resultslog.py) defines column order and typed reads. Keep schema-backed names and types there rather than maintaining a prose copy.

Execution identity must preserve facts that cannot be reconstructed later: the model's content digest when a tag moves, harness and pack versions, and the suite commit that produced the result. A fixed seed supports reproducibility; a blank seed requests independent samples. Split input/output token counts support prefill and decode diagnostics. Outcome meanings are defined below. For coding-run settings, condition metadata, and timing compatibility, see the [ladder guide](../ladder-build.md).

Deliberately excluded as first-class columns: the sampling long-tail (top_p, top_k, repeat_penalty, …) and per-tool-call detail — recorded compactly in `sampling_params` when varied, kept out of the eyeball-able core otherwise. `temperature` and `thinking` were promoted to columns (2026-07-17) because they're the two dials you'd actually sweep and filter the report by. The column records only an applied value; what each request actually carried is in `sampling_params.sent_temperature` (see [Reading temperature in results](../ladder-build.md#reading-temperature-in-results)).

---

## Grading mechanism

Resolved 2026-07-17 (grilling session). Settles the R6 grading question for the v1 coding pack. Graders are original (the reference repo is unlicensed — see Dependencies) and harness-neutral (the load-bearing design rule: no harness-specific shaping lives in the task-pack).

**Core principle (from the Pi smoke test):** a grader observes the *workspace filesystem*, never the model's transcript. In that test the agent claimed success and *did* write the file — into a self-invented sibling directory. Any grader that trusts the model's account would have scored that a pass; one that checks the expected path catches it.

- **Behavioral by default: run the code.** After the harness run completes, the grader executes the produced artifact (imports it, or runs it as a subprocess with known inputs) and checks what it *does*. A grader pass means the code works, regardless of how the agent solved it. The runner records the final outcome under the taxonomy below. File-state inspection (asserting on file content/existence without executing) is reserved for the occasional task where behavior genuinely isn't the point (e.g. "create this config file").
- **Correctness via assertion tests as the norm.** Each task has a hidden test with hand-written expected values (`assert solution(input) == known_output`, plus edge cases). Self-documenting and pins the specific behaviors that matter, without the whitespace/ordering/precision fragility of byte-diffing two implementations. A **golden reference** (write a correct solution once, run both, compare) stays available per-task for any task whose input space is too large/awkward to hand-derive — expected to be the exception.
- **Python-only for v1, as a `coding-python` pack.** All five v1 tasks are Python; grading is a plain assert script / `pytest` in one environment. Language is a *pack-level* dimension: a future JS pack is new self-contained content (R8), not a runner change — the pack is named `coding-python` so no one is tempted to cram another language in and contaminate the cross-model comparison.
- **Stdlib-only for v1.** Tasks are constrained so a correct solution needs nothing beyond the Python standard library — hermetic grading, no install step in the hot path, nothing that drifts and silently changes a result months later (protecting R9's March-vs-June comparability). Real agent capability (parsing, data transforms, file I/O, a CLI) is fully exercisable in stdlib.
  - **Known, deliberate gap:** stdlib-only measures *core competence* — reasoning, instruction-following, putting output in the right place — but **not** whether a model knows real-world library APIs (small local models are prone to hallucinating library functions). That is a separate, real daily-driver skill. It is deferred on purpose: a future "real-world library" pack (its own pinned deps, per R8) covers it *once you know which models clear the stdlib bar* — walk before run. Logged here so adding it is a deliberate step, not a forgotten one.
- **Artifact contract: how the Pi caveat is caught mechanically.** Each task declares an exact artifact path and interface (e.g. `solution.py` exposing `top_words(text, n)`, or "write `output.csv`"). This contract is part of the harness-neutral task prompt the agent receives, and the grader asserts against that exact path. For output written to the wrong location, the grader reports `no_artifact`. The runner separately checks Pi tool use before recording the final outcome.

**Outcome taxonomy** (feeds the log's `status` + `failure_reason` columns; honors R12's fail-vs-error distinction):

- `status = error` means **the eval infrastructure failed**, so the row is not a valid measurement and should be re-run, not counted: harness infrastructure failure, Ollama unreachable, a bug in the grader itself.
- `status = fail` means **the model didn't deliver the task**, with `failure_reason` recording which: `wrong_answer` (ran, assertions failed), `no_artifact` (nothing produced, or wrong path), `no_tool_calls` (completed Pi run with no structured tool call), `timeout` (exceeded the cap), `crash` (syntax error / unhandled exception on run).
- `status = pass`: assertions all passed and the runner did not classify the run as `no_tool_calls`.
- **Timeout is mandatory** because behavioral grading executes model-written code that can hang: a fixed, generous per-task wall-clock cap (e.g. 2–3 min, tuned once after first runs) → `fail` / `timeout`.

For a completed Pi run, a valid transcript with no structured tool call produces `no_tool_calls`, including seeded artifacts and artifacts that pass grading. Plain text containing JSON commands is not tool use. Agent and grader timeouts retain `timeout`. Infrastructure errors retain their original reason. Missing, malformed or incomplete transcripts keep the original verdict. Other harnesses keep their existing grading behavior. Historical rows remain unchanged.

Infrastructure exits remain errors with their reason retained. Proven upstream outages before any accepted model response remain errors, including at the agent cap. Other explicit model termination and agent timeouts are scored failures.

**Boundary:** the *isolation mechanism* itself is settled in the "Isolation & metrics" section. Grading assumes it runs in whatever isolated workspace that provides. The concrete tasks these graders run against are in "Coding task-pack (`coding-python`, v1)".

---

## Isolation & metrics

Resolved 2026-07-17 (grilling session), updated 2026-12-24 for harness write confinement. The metric-extraction details were verified against the live Ollama API on this machine.

**What isolation must guarantee (scoped deliberately):**

- **(i) No cross-run contamination** — hard requirement; the same task runs many times (R14 repetitions, sweeps) and one run's leftover files must never fake another's result.
- **(ii) No writes outside the run's approved paths** — a model may try a relative or absolute path, but the operating-system sandbox must refuse every write outside that run's workspace and the selected harness's required state or configuration folders, except for `/dev/null`, which every harness may write to.
- **Reads and network remain open.** The sandbox confines writes; it does not restrict what a harness can read or where it can connect.

**Sandboxing mechanism:**

- **A fresh run folder per eval** (`tempfile.mkdtemp()`), used as the harness's working directory, with a `tmp` subfolder selected by `TMPDIR`, `TEMP`, and `TMP`. The harness process runs under macOS `sandbox-exec`: reads and network keep their current behavior, while writes are denied by default and allowed only inside the run workspace and required harness state or configuration folders (for example Claude Code's own configuration folder). The grader and eval runner stay outside the sandbox. Literal `/tmp` writes remain blocked. Every harness may also write to `/dev/null`, which keeps nothing; all other devices stay refused. Two harnesses are adjusted so their shell tools can start inside this boundary: Claude Code ignores `TMPDIR`, so `CLAUDE_CODE_TMPDIR` also points at the run's `tmp`; Qwen-Code's interactive shell needs a pseudo-terminal, which the sandbox refuses, so `harnesses/qwen_code_settings.json` turns it off. Refused writes are kept in the harness stderr log and summarized in the result row's notes, including for passing runs. Notes retain only the error kind and denied path, including matches inside a single large JSON line.
- **No personal setup in Qwen-Code runs:** each run gets a new, empty home folder, so the model never sees the owner's settings, skills, language rules or memories, or a memory another run saved. `harnesses/qwen_code_settings.json` also turns off automatic memory, which could start a second agent whose model calls were counted as the run's own. The home folder stays in the system temp folder after the run and holds Qwen-Code's own session record. Rows run this way carry a `qwen-code-settings` tag in their `condition`, so the report keeps them apart from older rows.
- **Keep-on-fail lifecycle:** delete the workspace on `pass`; on `fail`/`error`, leave it and record its path in `notes`. Refused-write summaries stay in the append-only result row even when a passing workspace is deleted.
- **Seeding:** a task declares its input files (e.g. `input.csv` for a filter task); the runner copies them into the fresh workspace before the harness starts. This lives in the harness-neutral task definition, never in an adapter.

**Metric extraction — a logging proxy at the serving layer, not per-harness output parsing:**

- All harnesses are pointed at a **thin logging proxy in front of Ollama** via their existing base-URL/host config (adapter glue: Pi provider `baseUrl`, Qwen-Code `OPENAI_BASE_URL`, Goose `OLLAMA_HOST`, Claude Code `ANTHROPIC_BASE_URL`). The proxy forwards each call and records token counts and timing. This is **harness-neutral by construction** — the harnesses don't know it exists, zero metric logic lives in the adapters, and a harness changing its stdout format cannot break metric capture. One small proxy is plainer *and* more robust than three independently-rotting output parsers (R13).
- **Per-run metrics = summed across the many agentic calls** in that run (a task is a multi-step loop, not one call).
- **Verified field availability (2026-07-17):** token counts are uniform on both Ollama endpoints — native `/api/chat` returns `prompt_eval_count`/`eval_count`; the OpenAI-compat `/v1` path returns `usage.{prompt,completion}_tokens`. Memory comes from `/api/ps` (`size_vram`). **Timing is *not* uniform:** the native path returns nanosecond `*_duration` fields, the `/v1` path returns none — so Ollama's intrinsic decode speed is unavailable for `/v1`-routed harnesses.
- **Cloud task traffic uses the same proxy.** Route selection and credentials are defined in the [ladder guide](../ladder-build.md). Direct-call benches use their selected server without a harness or logging proxy.

**Sequential execution (coupled decision):**

- **Runs execute one (model, harness, task, repetition) at a time, never in parallel.** Required for correctness, not just simplicity: Ollama serving two models at once makes them contend for the GPU, so tok/s and memory would measure *contention*, not the model. Sequential also makes proxy attribution trivial — every call in the current window belongs to the current run, no request tagging needed. Slower wall-clock than a parallel sweep, but a personal suite run overnight doesn't care, and parallelism would corrupt the very numbers being collected.

**tok/s definition:**

- **`decode_tokens_per_sec` is proxy-measured end-to-end wall-clock throughput** (`completion_tokens / generation-time`), one uniform definition for every harness. Chosen over Ollama's intrinsic `eval_duration` speed for two reasons: (1) *comparability* — intrinsic timing exists only on the native path, so using it would measure Goose and Qwen-Code differently and silently break the cross-harness comparison the suite exists for; (2) *relevance* — the daily-driver question is "fast enough to not hate," and end-to-end latency is what you actually feel. With streaming (agent harnesses stream by default) the proxy can split time-to-first-token (≈ prefill) from inter-token time (≈ decode) to fill both schema columns; without streaming it reports one blended rate.

- **`ollama_tokens_per_sec` is a separate native measurement.** For local Ollama replies that include `eval_count` and `eval_duration`, record their ratio in tokens per second. Direct speed, tool, and classify bench rows use this value; local harness rows use the totals collected by the proxy. The scorecard shows the median for each cell or bench. Leave it blank when native measurements are absent, including counts-only cloud replies. Do not estimate it from another timing value. This field does not replace or mix with the end-to-end `decode_tokens_per_sec` metric above.

---

## Coding task-pack (`coding-python`, v1)

The original five tasks remain the smoke pack. For current versions and grader changes, see the [ladder guide](../ladder-build.md). All are Python stdlib-only; graded behaviorally per the "Grading mechanism" section; run in a fresh temp dir per the "Isolation & metrics" section.

**Design of the set:**

- **Five tasks, as an empirically-grown starting point — not a fixed target.** Resolution comes from *difficulty spread* + repetitions (R14), not raw task count; guessing a larger set up front is speculative over-building (R13). The growth rule: **add tasks when real sweeps show two combos tying, or a capability gap you notice in practice** — data-driven, cheap under R8.
- **Calibrated hybrid axis.** Capability-spread is the backbone (each task a distinct real skill, matching varied daily-driver work), with difficulty tuned across the five to ladder **floor → ceiling**. The floor task turns "can it tool-call at all" into a clean yes/no (the sub-15B gate); the ceiling task keeps strong combos from tying at 5/5; the middle three profile distinct skills. A combo's pass/fail *pattern* across the five is its daily-driver profile: can it act (1) → build (2) → modify safely (3) → verify (4) → sustain a scoped job (5).

**The five tasks** (prompt wording below is indicative; artifact contract and grading are binding):

| # | id | Capability | Difficulty | Artifact contract | Grading |
|---|---|---|---|---|---|
| 1 | `create_file` | Tool-use floor | Floor | write `output.txt` (workspace root) | exists at path AND content == `READY`; final outcomes follow the [grading contract](#grading-mechanism) |
| 2 | `implement_function` | Implement from spec | Easy–med | `wordcount.py` exposing `top_words(text, n)` | assert cases incl. a **tie-break** (ties → alphabetical) and **n > distinct** (spec-adherence probes) |
| 3 | `edit_code` | Surgical edit | Med | seed `calc.py` (add/sub/mul) → add `divide` | `divide` works + raises `ValueError` on `/0` **AND existing ops still pass** (regression check = the real probe) |
| 4 | `write_tests` | Comprehension + verification | Med–hard | seed `is_valid.py` (correct `is_valid_password`) → write `test_is_valid.py` | Mutation grading; see the [current grader](../../tasks/coding_python/write_tests/grade.py) for the seed and mutant set. Kills `assert True`. |
| 5 | `multi_step` | Directed orchestration / stamina | Ceiling | Seeded CSV, Python module, and report; interfaces are owned by the [task prompt](../../tasks/coding_python/multi_step/prompt.md) | See the [current grader](../../tasks/coding_python/multi_step/grade.py) for independent input checks and report validation. |

The five skills are distinct: **create / write / edit / verify / orchestrate**. Slots 3 and 4 both touch seeded code but probe different things: directed editing versus inferring intended behavior. Sweeps found the original pack too easy to separate strong contenders. For the staged difficulty ladder, see the [ladder guide](../ladder-build.md).

### Usage model — why prompts are written director-style (load-bearing)

The daily-driver combo will **not** be prompted by a human in practice. A frontier model orchestrates: it decomposes the work, writes the prompts, and directs the local (model × harness) combo, which *executes* scoped instructions. This changes what the eval should measure:

- **Prompts are written as a skilled director would write them** — unambiguous, explicit artifact contract, acceptance criteria stated — because that is the realistic input distribution the combo will see. This is not cosmetic: it makes pass/fail reflect *execution capability* rather than luck at interpreting a vague ask, which also **improves determinism** (prompt ambiguity removed as a confound).
- **What is measured:** faithful, bounded execution of a precise spec. **What is deliberately not measured:** resolving vague requirements or planning a whole feature — the frontier does that, not the local combo.
- **Over-reaching is a first-class failure mode** (doing more/different than instructed — the Pi-caveat misplacement, or "helpfully" refactoring uninvited code). Already probed by #1's exact-path/exact-content and #3's don't-break-existing regression check.
- **Slot 5 is *directed* multi-step, not autonomous planning:** the frontier still hands the combo scoped chunks that take several tool calls, and the harness must carry a shaky small model through them (where Goose's tool-call repair vs. Pi's minimalism should show) — but the prompt specifies the steps; the combo doesn't invent the decomposition.
- **No frontier model in the v1 eval loop.** A real frontier-in-the-loop (writing/reviewing/retrying prompts at run time) would reintroduce nondeterminism, add a per-run API dependency and cost, and mean evaluating the frontier's prompting as much as the local combo (against R13). The static director-quality prompts *approximate* the frontier deterministically — ~90% of the realism, none of the moving parts.

**Do not "simplify" these prompts back to casual human asks** — that quietly breaks the eval's realism, because the combo would then be tested on an input distribution it will never see in use.

---

## Cloud backends & cost

Ollama Cloud use is credit-metered, so a blank cost must not be interpreted as free access. For permitted routes, free eligibility, and credentials, see the [ladder guide](../ladder-build.md).

**Backend taxonomy** (all selected per-model via config, per R5 — not a global mode):

- **Local Ollama** — models served on the Mac. Full metrics: tok/s + `peak_memory_mb`. No cost.
- **Cloud backends** host models remotely, so local VRAM is not measured and speed includes network time. See the ladder guide for provider-specific execution behavior.
- **Historical metered rows** may contain dollar costs derived from token counts and a price table. The current execution policy is defined in the ladder guide.

**Reference bar.** Large open models provide a comparison target for the local pick. Historical Ollama Cloud measurements remain in the log; their existence does not authorize another cloud run.

**Proprietary frontier via subscription-headless — deferred, with a known blocker.** Running Claude/GPT headless on a *subscription* works in that vendor's own client, but the three eval harnesses (Pi, Qwen-Code, Goose) expect **API keys**, not subscription **OAuth** — subscription auth is generally tied to the vendor's own tool. So "frontier on my subscription *inside a harness*" is not assumed to work in v1 (unverified per-harness; do not bank on it). If a harness turns out to support it, it's an additive backend later — the reference bar does not depend on it.

**Cost representation.** A blank dollar cost means no verified per-run price was recorded. Do not invent a token-price estimate in the append-only log. F2 owns the scoring rule; cost remains separate context.

---

## Acceptance Examples

- AE1. **Covers R2, R12.** Given a sweep of 2 models × 3 harnesses, when Goose errors on one task with model A, the remaining combinations still run and the log shows the Goose/model-A failure with its reason.
- AE2. **Covers R5, R11.** Given eligible local and cloud runs, the report compares them under F2 and leaves unavailable memory or cost measurements blank.
- AE3. **Covers R9, R10.** Given eval runs from three different weeks, when the report command runs, results from all three weeks are comparable in one view — no per-run files to diff by hand.
- AE4. **Covers R4, R8.** Given a new harness worth testing appears, when it's added, the work is confined to new harness-specific configuration/glue — task definitions and grading logic stay unchanged (the new adapter may transform prompts for its harness's constraints).

---

## Success Criteria

- Korab can pick a daily-driver local model from the report output rather than from vibes.
- When a new model drops, going from "ollama pull" to fresh comparison rows in the report is a single command plus wait time.
- A model that would fail basic tool-calling (the sub-15B floor the research identified) is caught by the tool-reasoning bench before it's ever trusted on a real repo.
- Speed/quality/cost trade-offs between any two models — including local vs. cloud — are answerable with numbers from one report view.
- The codebase is understandable end-to-end by its owner; making a change (new task, new model entry) is a minutes-level edit, not a project.
- Handoff quality: a planner can implement this without inventing product behavior — grading is deterministic pass/fail per task (R6), and matrix behavior, failure handling, and report content are specified here. The exact per-task grading mechanism is deliberately deferred to planning (see Outstanding Questions).

---

## Scope Boundaries

- Eval domains beyond coding (general reasoning, personal-assistant/agentic tasks) — deferred; they arrive later as new task-packs, which R8 exists to make cheap.
- ~~Claude Code~~ **ADDED 2026-08-08 as the fourth harness** — the v1 deferral rested on two research claims, and measurement settled them differently. (a) *"No native local-endpoint path"* — **wrong**: Ollama serves an Anthropic-compatible `/v1/messages`, so Claude Code needs no translation layer, only env redirection. This is what made the addition cheap, and it validated R4's bet that a fourth harness is glue rather than rework. (b) *"~29k-token request overhead"* — **right in spirit, and it is the real cost**: measured 23,167 input tokens on a trivial isolated prompt, and a 241,500-token mean per graded task. That shows up as ~162s/task versus Pi's ~43s (≈4×) at comparable decode. It did **not** cost accuracy: 14/15 (93%), third of four local harnesses. Two adapter safeguards turned out to be correctness-critical rather than hygiene — scrubbing `ANTHROPIC_API_KEY` (a stray credential would silently benchmark a hosted frontier model into the append-only log) and isolating `CLAUDE_CONFIG_DIR` (otherwise the user's global CLAUDE.md + MCP servers add ~15k tokens of prompt shaping the other three never receive, breaking comparability).
- Hermes Agent as a harness — still deliberately dropped for v1 (no small-model accommodation its peers lack). Addable later via R4.
- Codex CLI — swapped out for Qwen-Code by explicit choice; also addable later.
- No web server, accounts, or hosted dashboard. **Updated 2026-12-25:** `cli.py view` writes the results as one local page that needs no server or network, beside the CLI report.
- No automated model discovery/downloading — pulling models is manual and stays that way.
- Not a contribution back to the reference repo — this is a personal fork-in-spirit, free to diverge.

---

## Key Decisions

- **Pi + Qwen-Code + Goose as the v1 harness trio**: three distinct harness philosophies (minimal-overhead, vendor-native, small-model-accommodating with tool-call repair), so results reveal harness-architecture effects, not just model rankings. Backed by research: Pi's <1k-token overhead vs. Claude Code's ~29k; Goose's toolshim uniquely enables evaluating genuinely small (7–14B) models.
- **Brand-matching is not the pairing signal**: research contradicted the "Qwen model needs Qwen harness" hunch (Qwen3.6 scored better in Codex CLI than in Qwen-Code). What predicts success is harness accommodation of small models — the suite's harness dimension exists to keep testing this.
- **Build a domain-agnostic runner rather than fork the reference repo**: the repo's fixed coding-specific scripts would need a rewrite the first time a non-coding domain is added; paying the design cost once up front was chosen deliberately.
- **Append-only log + report command over per-run CSV files**: three of four stated success goals (daily-driver choice, tracking over time, objective comparison) are about *reading* accumulated results, not writing them.
- **Direct-call benchmarks included in v1**: cheap to port from the reference repo and they supply the tok/s and tool-calling-floor numbers the harness runs alone wouldn't.

---

## Dependencies / Assumptions

- Ollama installed and serving models locally on the Mac (confirmed current setup).
- Original harness smoke results were recorded on 2026-07-17. Current adapter configuration and screening instructions live in the [ladder guide](../ladder-build.md). Graders must assert against the workspace filesystem, never the transcript; R3's isolation remains load-bearing.
- Goose's headless mode is non-interactive (a single initial prompt, no follow-up user messages) but still agentic — the model executes multi-step tool calls until done. Confirm this at the harness smoke-test: if Goose truly allowed only one model turn, the coding pack would be infeasible on it.
- The reference repo has **no license** (verified 2026-07-17: no LICENSE file, no README statement — default copyright applies). Task content and grading scripts must NOT be copied verbatim. Working decision: write original tasks and graders inspired by the repo's *structure* (5 small agent tasks, deterministic grading, speed/memory bench, tool-reasoning bench) — the ideas aren't copyrightable, the expression is, and authoring graders is part of the learning goal anyway.
- Cloud-model eligibility and cost interpretation are owned by "Cloud backends & cost" and the linked execution guide.

---

## Outstanding Questions

### Deferred to Planning

- ~~[Affects R6][Technical] Exact grading mechanism per coding task~~ — RESOLVED 2026-07-17: behavioral grading (run the code) with hand-written assertion tests, stdlib-only Python, against a declared artifact path. Full detail in the new "Grading mechanism" section below.
- ~~[Affects R3][Technical] How harness runs are sandboxed (temp dirs vs. git worktrees) and how per-run token counts are extracted~~ — RESOLVED 2026-07-17, updated 2026-11-08. See "Isolation & metrics" above for the current isolation and metrics contracts.
- ~~[Affects R9][Technical] Log storage format (single CSV vs. SQLite)~~ — RESOLVED 2026-07-17: single append-only **CSV** with aggregation in code. Full rule and schema in the new "Results log format" section below.
- [Affects R7][Needs research] Whether the reference repo's benchmark scripts run as-is against the current Ollama API version or need touch-ups.
- ~~[Affects R11][Technical] Cost computation source for cloud models~~: see "Cloud backends & cost" for the current decision.

## Deferred / Open Questions

### From 2026-07-16 review

- **~~Daily-driver decision undefined when harness rankings disagree~~** — RESOLVED 2026-07-17: the question dissolved once it was established that no incumbent daily harness exists — the choice is a (model, harness) *pair*, so no harness's numbers need to govern. Full decision rule now lives in Key Flows / F2. (Original issue: with three deliberately different harnesses, Model A can win in Goose while Model B wins in Pi, and F2 gave no rule for which harness's numbers govern the choice.)

  <!-- dedup-key: section="key flows f2 success criteria" title="dailydriver decision undefined when harness rankings disagree" evidence="Outcome: A defensible, numbers-backed model choice." -->
