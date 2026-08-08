---
date: 2026-07-16
topic: local-model-eval-suite
---

# On-Device Local Model Eval Suite

## Summary

A personal CLI eval suite for benchmarking models — local (Ollama) and cloud APIs — on coding-agent tasks, run headless through three deliberately different harnesses: Pi (minimal-overhead), Qwen-Code (vendor-native), and Goose (small-model-accommodating). Model, harness, and task-pack are independent dimensions; every run appends to a persistent log, and a built-in report command compares models, harnesses, and runs over time.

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
  - **Steps:** Run the report command → read the comparison table (pass rates, tok/s, memory, cost, last-run date per model/harness) → optionally filter to specific packs or date ranges → apply the daily-driver decision rule (below) → for close calls, re-run the contenders with repetitions (R14) before deciding.
  - **Outcome:** A defensible, numbers-backed choice of a (model, harness) pair.
  - **Covered by:** R10, R11, R14
  - **Daily-driver decision rule** (resolved 2026-07-17): The choice is a **(model, harness) pair**, not a model in the abstract — no incumbent daily harness exists, so the suite informs the harness adoption too, and cross-harness disagreement is information about pairs rather than a conflict needing a governing harness. **Best cell wins**: rank individual (model, harness) cells; never average a model across harnesses (averaging buries the pairing effects the harness dimension exists to reveal). A model's spread across harnesses stays visible as a secondary robustness signal. **Pass rate ranks cells; tok/s breaks ties.** The pick is **local-first**: only local cells compete for the daily-driver slot; cloud cells are ranked in the same view as the reference bar and as standing options if that stance changes. **Close-call trigger:** when the top local cells are within one task (≤20 points) of each other on a single run, re-run the contenders at N=5 (R14) before deciding.

**KNOWN FLAW, found in use 2026-08-07 — needs a decision, not yet fixed.** The close-call trigger has no "already satisfied" exit, so it fires on *any* sub-20-point gap including after the N=5 re-run it prescribes. In the first real sweep the top two cells tied at 100%, the re-run happened, and the report still advised re-running — advice that can never be discharged, because two genuinely close cells stay close. The same shape appeared a second time in the report's error-row advisory, which kept saying "re-run cloud×goose×{multi_step,write_tests}" after those re-runs had landed and passed (the original error rows correctly remain, being append-only, but nothing checks for replacement rows). Two instances make it a pattern in how the report gives advice rather than a one-off. Options: (a) suppress the trigger once the contenders have N≥5, (b) keep advising but mark it satisfied, (c) decide close calls on tok/s outright once pass rates are statistically indistinguishable — which is what actually happened in practice, since a 1-run-in-40 gap is noise and Pi's consistent 14% speed lead was the real separator.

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

- R9. Every run appends a record to a persistent, append-only results log capturing at minimum: timestamp, model (full tag/quantization identifier), backend, harness and harness version, task-pack and task-pack version, task, repetition index, pass/fail, tokens used, and wall time. Cloud runs additionally record dollar cost; local runs additionally record tokens/sec and memory. Version fields exist because harness updates and task edits shift pass rates independently of models — without them, a March-vs-June comparison is permanently ambiguous.
- R10. A report command reads the log and prints a comparison table — per model/harness: pass rate, tokens/sec, cost, and last-run date — without any hand-querying. The report supports optional filtering by task-pack and date range.
- R11. The report presents shared columns (pass rate, tokens/sec) for all models, plus backend-specific columns — dollar cost for cloud runs, memory for local runs — so "is the local model good enough?" is answerable on the shared axes with the backend-specific costs visible alongside.
- R12. When a task fails or a harness errors mid-run, the run is recorded as a failure with a reason and the sweep continues; one bad combination never aborts the rest of the matrix.

**Learning and tinkerability**

- R13. The suite stays small enough to read end-to-end. Prefer fewer, plainer components over frameworks — tinkering with it is a primary use case, not an afterthought.

---

## Results log format

Resolved 2026-07-17 (grilling session). Settles the R9 storage-format question.

**Format decisions**

- **Single append-only CSV**, not SQLite. At this suite's scale (a full sweep ≈ 10 models × 3 harnesses × 5 tasks ≈ 150 rows; months of releases plus N=5 re-runs stay in the low thousands), storage performance is a non-issue, so the choice rests on ergonomics. CSV wins on raw readability and hand-correctability — you can `cat`/grep/eyeball the log and confirm the runner did what you think, which matters most early when the runner isn't yet trusted.
- **Aggregation lives in code, not in the storage layer.** The report reads the whole log into memory each run (plain Python or pandas) and computes group-bys, filters, and pass-rate fractions itself. This is what makes CSV sufficient and keeps "how pass rate is computed across repetitions" visible as readable code (R13). Reversible: if the report ever outgrows in-code aggregation, a ~15-line CSV→SQLite converter is the escape hatch — but the format is sticky in practice because the append-only rule means a migration must carry every historical row faithfully, so this is decided now rather than deferred.
- **Append-only, with one carve-out.** Never edit a row to change a *legitimate outcome* — that's the integrity rule the append-only design exists for. Hand-fixing a *demonstrably wrong* row (one a config bug or misconfiguration wrote) is allowed and expected; leaving known-bad rows in place would poison the raw view that CSV was chosen to preserve.
- **Fixed wide schema, blank cells for N/A** — not a long/tidy `(run, metric, value)` layout, not per-row schema versioning. Keeps one run = one readable line. Backend-specific columns (cloud `cost_usd`; local `*_tokens_per_sec`, `peak_memory_mb`) exist from day one and are simply blank on the inapplicable side (matches AE2). New metrics later = add a column; old rows read as blank for it — a cost paid maybe twice a year, deliberately preferred over extensibility machinery the suite doesn't need (R13).

**Columns** (front-loaded to minimize future schema churn; completeness concentrated on values that cannot be reconstructed after the fact):

| Group | Columns |
|---|---|
| Identity / dimensions | `run_id`, `timestamp` (ISO 8601), `model_tag` (full tag incl. quantization), `model_digest` (Ollama content hash — the only thing proving two dated runs used the same weights when a `:latest` tag has moved), `backend_type` (`local`\|`cloud`), `backend_name`, `harness` (`pi`\|`qwen-code`\|`goose`\|`direct`), `harness_version`, `task_pack`, `task_pack_version`, `task`, `repetition_index` |
| Run parameters | `context_length`, `temperature`, `thinking` (reasoning level/budget — for these reasoning models it moves results more than temperature does), `seed` (fixed → reproducible repetitions; blank → independent samples), `suite_commit` (git SHA of the eval suite that produced the row — the R9 version field that ties every result to the exact grader/adapter code), `sampling_params` (compact `k=v;k=v` blob for the long tail — top_p, top_k, repeat_penalty, num_predict, etc.; blank/default when untouched — the permanent escape valve so a new sampling knob never forces a schema change) |
| Outcome | `status` (`pass`\|`fail`\|`error` — harness errors kept distinct from task failures per R12), `failure_reason` (blank on pass) |
| Performance / cost | `prompt_tokens`, `completion_tokens`, `total_tokens` (split so the speed bench's prefill-vs-decode fits without new columns), `wall_time_s`, `prefill_tokens_per_sec`, `decode_tokens_per_sec` (local + Ollama Cloud, network-inclusive), `peak_memory_mb` (local only — blank for remote/cloud backends), `cost_usd` (metered runs only — blank for subscription-flat backends; see "Cloud backends & cost") |
| Benchmark / ops | `condition` (generic slot for the speed bench's prompt-size sweep, e.g. `prompt_size=512`; blank for coding tasks), `notes` (free text; also where a hand-correction is annotated) |

Deliberately excluded as first-class columns: the sampling long-tail (top_p, top_k, repeat_penalty, …) and per-tool-call detail — recorded compactly in `sampling_params` when varied, kept out of the eyeball-able core otherwise. `temperature` and `thinking` were promoted to columns (2026-07-17) because they're the two dials you'd actually sweep and filter the report by.

---

## Grading mechanism

Resolved 2026-07-17 (grilling session). Settles the R6 grading question for the v1 coding pack. Graders are original (the reference repo is unlicensed — see Dependencies) and harness-neutral (the load-bearing design rule: no harness-specific shaping lives in the task-pack).

**Core principle (from the Pi smoke test):** a grader observes the *workspace filesystem*, never the model's transcript. In that test the agent claimed success and *did* write the file — into a self-invented sibling directory. Any grader that trusts the model's account would have scored that a pass; one that checks the expected path catches it.

- **Behavioral by default — run the code.** After the harness run completes, the grader executes the produced artifact (imports it, or runs it as a subprocess with known inputs) and checks what it *does*. "Pass" = the code works, robust to *how* the agent solved it. File-state inspection (asserting on file content/existence without executing) is reserved for the occasional task where behavior genuinely isn't the point (e.g. "create this config file").
- **Correctness via assertion tests as the norm.** Each task has a hidden test with hand-written expected values (`assert solution(input) == known_output`, plus edge cases). Self-documenting and pins the specific behaviors that matter, without the whitespace/ordering/precision fragility of byte-diffing two implementations. A **golden reference** (write a correct solution once, run both, compare) stays available per-task for any task whose input space is too large/awkward to hand-derive — expected to be the exception.
- **Python-only for v1, as a `coding-python` pack.** All five v1 tasks are Python; grading is a plain assert script / `pytest` in one environment. Language is a *pack-level* dimension: a future JS pack is new self-contained content (R8), not a runner change — the pack is named `coding-python` so no one is tempted to cram another language in and contaminate the cross-model comparison.
- **Stdlib-only for v1.** Tasks are constrained so a correct solution needs nothing beyond the Python standard library — hermetic grading, no install step in the hot path, nothing that drifts and silently changes a result months later (protecting R9's March-vs-June comparability). Real agent capability (parsing, data transforms, file I/O, a CLI) is fully exercisable in stdlib.
  - **Known, deliberate gap:** stdlib-only measures *core competence* — reasoning, instruction-following, putting output in the right place — but **not** whether a model knows real-world library APIs (small local models are prone to hallucinating library functions). That is a separate, real daily-driver skill. It is deferred on purpose: a future "real-world library" pack (its own pinned deps, per R8) covers it *once you know which models clear the stdlib bar* — walk before run. Logged here so adding it is a deliberate step, not a forgotten one.
- **Artifact contract — how the Pi caveat is caught mechanically.** Each task declares an exact artifact path and interface (e.g. `solution.py` exposing `top_words(text, n)`, or "write `output.csv`"). This contract is part of the harness-neutral task prompt the agent receives, and the grader asserts against that exact path. Output written to the wrong location auto-fails as `no_artifact` — no transcript-reading anywhere in the loop.

**Outcome taxonomy** (feeds the log's `status` + `failure_reason` columns; honors R12's fail-vs-error distinction):

- `status = error` means **the eval infrastructure failed — this row is not a valid measurement** and should be re-run, not counted: harness crash, Ollama unreachable, a bug in the grader itself.
- `status = fail` means **the model didn't deliver the task**, with `failure_reason` recording which: `wrong_answer` (ran, assertions failed), `no_artifact` (nothing produced, or wrong path), `timeout` (exceeded the cap), `crash` (syntax error / unhandled exception on run).
- `status = pass` — assertions all passed.
- **Timeout is mandatory** because behavioral grading executes model-written code that can hang: a fixed, generous per-task wall-clock cap (e.g. 2–3 min, tuned once after first runs) → `fail` / `timeout`.

**Boundary:** the *isolation mechanism* itself is settled in the "Isolation & metrics" section. Grading assumes it runs in whatever isolated workspace that provides. The concrete tasks these graders run against are in "Coding task-pack (`coding-python`, v1)".

---

## Isolation & metrics

Resolved 2026-07-17 (grilling session). Settles the R3 sandboxing + metric-extraction question. Verified against the live Ollama API on this machine.

**What isolation must guarantee (scoped deliberately):**

- **(i) No cross-run contamination** — hard requirement; the same task runs many times (R14 repetitions, sweeps) and one run's leftover files must never fake another's result.
- **(ii) No *accidental* host-file writes** — a confused relative path must land on scratch, not your real repos. Cheap mitigation, not hard enforcement.
- **Out of scope for v1:** defending against *deliberate* absolute-path escape (the models are sometimes wrong, not adversarial), and git-diff baselines (grading asserts against a declared artifact path, so no tree-diff is needed). The Pi caveat — agent wrote to a self-invented sibling dir — is an *accidental* misplacement already caught by the artifact-path contract as `no_artifact`; it does not justify OS-level sandboxing.

**Sandboxing mechanism:**

- **A fresh system-temp dir per run** (`tempfile.mkdtemp()`), used as the harness's working directory. System temp keeps it safely off your repo tree (satisfies accidental-(ii)); a new dir per run satisfies (i). Not git worktrees (their change-detection value is moot under artifact-path grading) and not containers (heavier than the threat warrants) — the plainest thing that works (R13).
- **Keep-on-fail lifecycle:** delete the workspace on `pass`; on `fail`/`error`, leave it and record its path in `notes`. Failures are the only runs worth inspecting, and the workspace is the only place the *why* lives (the log records that it failed, not the half-written files). Passing runs vanish so a 150-workspace sweep doesn't accumulate.
- **Seeding:** a task declares its input files (e.g. `input.csv` for a filter task); the runner copies them into the fresh workspace before the harness starts. This lives in the harness-neutral task definition, never in an adapter.

**Metric extraction — a logging proxy at the serving layer, not per-harness output parsing:**

- All harnesses are pointed at a **thin logging proxy in front of Ollama** via their existing base-URL/host config (adapter glue: Pi provider `baseUrl`, Qwen-Code `OPENAI_BASE_URL`, Goose `OLLAMA_HOST`, Claude Code `ANTHROPIC_BASE_URL`). The proxy forwards each call and records token counts and timing. This is **harness-neutral by construction** — the harnesses don't know it exists, zero metric logic lives in the adapters, and a harness changing its stdout format cannot break metric capture. One small proxy is plainer *and* more robust than three independently-rotting output parsers (R13).
- **Per-run metrics = summed across the many agentic calls** in that run (a task is a multi-step loop, not one call).
- **Verified field availability (2026-07-17):** token counts are uniform on both Ollama endpoints — native `/api/chat` returns `prompt_eval_count`/`eval_count`; the OpenAI-compat `/v1` path returns `usage.{prompt,completion}_tokens`. Memory comes from `/api/ps` (`size_vram`). **Timing is *not* uniform:** the native path returns nanosecond `*_duration` fields, the `/v1` path returns none — so Ollama's intrinsic decode speed is unavailable for `/v1`-routed harnesses.
- **Cloud models bypass the proxy/Ollama** — token counts come from the API response `usage`. Cost computation source (provider API vs token × price table) stays a separate open item (R11).

**Sequential execution (coupled decision):**

- **Runs execute one (model, harness, task, repetition) at a time, never in parallel.** Required for correctness, not just simplicity: Ollama serving two models at once makes them contend for the GPU, so tok/s and memory would measure *contention*, not the model. Sequential also makes proxy attribution trivial — every call in the current window belongs to the current run, no request tagging needed. Slower wall-clock than a parallel sweep, but a personal suite run overnight doesn't care, and parallelism would corrupt the very numbers being collected.

**tok/s definition:**

- **Recorded tok/s is proxy-measured end-to-end wall-clock throughput** (`completion_tokens / generation-time`), one uniform definition for all three harnesses. Chosen over Ollama's intrinsic `eval_duration` speed for two reasons: (1) *comparability* — intrinsic timing exists only on the native path, so using it would measure Goose and Qwen-Code differently and silently break the cross-harness comparison the suite exists for; (2) *relevance* — the daily-driver question is "fast enough to not hate," and end-to-end latency is what you actually feel. With streaming (agent harnesses stream by default) the proxy can split time-to-first-token (≈ prefill) from inter-token time (≈ decode) to fill both schema columns; without streaming it reports one blended rate. Ollama's intrinsic speed may be captured as an optional secondary field on the native path later, but never mixed into the same column.

---

## Coding task-pack (`coding-python`, v1)

Resolved 2026-07-17 (grilling session). Specifies the concrete five tasks R6 calls for. All are Python stdlib-only; graded behaviorally per the "Grading mechanism" section; run in a fresh temp dir per the "Isolation & metrics" section.

**Design of the set:**

- **Five tasks, as an empirically-grown starting point — not a fixed target.** Resolution comes from *difficulty spread* + repetitions (R14), not raw task count; guessing a larger set up front is speculative over-building (R13). The growth rule: **add tasks when real sweeps show two combos tying, or a capability gap you notice in practice** — data-driven, cheap under R8.
- **Calibrated hybrid axis.** Capability-spread is the backbone (each task a distinct real skill, matching varied daily-driver work), with difficulty tuned across the five to ladder **floor → ceiling**. The floor task turns "can it tool-call at all" into a clean yes/no (the sub-15B gate); the ceiling task keeps strong combos from tying at 5/5; the middle three profile distinct skills. A combo's pass/fail *pattern* across the five is its daily-driver profile: can it act (1) → build (2) → modify safely (3) → verify (4) → sustain a scoped job (5).

**The five tasks** (prompt wording below is indicative; artifact contract and grading are binding):

| # | id | Capability | Difficulty | Artifact contract | Grading |
|---|---|---|---|---|---|
| 1 | `create_file` | Tool-use floor | Floor | write `output.txt` (workspace root) | exists at path AND content == `READY`; missing/misplaced → `fail`/`no_artifact` |
| 2 | `implement_function` | Implement from spec | Easy–med | `wordcount.py` exposing `top_words(text, n)` | assert cases incl. a **tie-break** (ties → alphabetical) and **n > distinct** (spec-adherence probes) |
| 3 | `edit_code` | Surgical edit | Med | seed `calc.py` (add/sub/mul) → add `divide` | `divide` works + raises `ValueError` on `/0` **AND existing ops still pass** (regression check = the real probe) |
| 4 | `write_tests` | Comprehension + verification | Med–hard | seed `is_valid.py` (correct `is_valid_password`) → write `test_is_valid.py` | **mutation-graded:** model's tests pass on the correct impl AND fail on **3 seeded mutants** (drop length / digit / letter check). Kills `assert True`. |
| 5 | `multi_step` | Directed orchestration / stamina | Ceiling | seed `sales.csv` → write `stats.py` (`total`, `top_product`) + `report.txt` | `stats.py` imports & both functions correct **AND** `report.txt` has the correct computed figures (two files + data read + cross-file dependency) |

The five skills are genuinely distinct — **create / write / edit / verify / orchestrate** — so two combos are unlikely to tie across all five. Slots 3 and 4 both touch seeded code but probe different things (directed edit vs. inferring intended behavior). Calibration values (3 mutants in #4; two-file scope in #5) are chosen to be strict enough to discriminate yet plain enough to grade (R13). **Difficulty levels are a v1 guess — expect to re-tune after the first real sweep** shows where combos actually cluster.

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

Resolved 2026-07-17 (verified against live pricing/docs). Settles the R11 cloud-cost question and refines R5's backend model. Preference: **subscription-flat backends over per-token metered APIs.**

**Backend taxonomy** (all selected per-model via config, per R5 — not a global mode):

- **Local Ollama** — models served on the Mac. Full metrics: tok/s + `peak_memory_mb`. No cost.
- **Ollama Cloud** — high-parameter open models (`:cloud` suffix, e.g. `deepseek-v3.1:671b`, `qwen3-vl:235b`, `gpt-oss:120b`) served by Ollama's hosted service. **Same API surface as local Ollama** (native `/api` + OpenAI-compat `/v1`, at `ollama.com`), so the logging proxy and metric extraction extend to it with *zero new mechanism* — same token fields, just forwarded to the remote host. Differences: no local VRAM to measure (`peak_memory_mb` blank), and tok/s is network-inclusive (consistent with the end-to-end wall-clock definition — it's what you'd feel). Cost is **subscription-flat** (Free / Pro $20-mo / Max $100-mo; GPU-time-within-quota, not per-token), so `cost_usd` is blank.
- **Metered API (non-default)** — a genuinely per-token provider path remains possible; only these runs populate `cost_usd` (token counts × price table).

**Reference bar.** R11's "how close is my local pick to a frontier model?" is answered in v1 by an **Ollama Cloud large open model** as the reference target — subscription-flat, reached through the same clean pipe, no metered-cost or auth friction.

**Proprietary frontier via subscription-headless — deferred, with a known blocker.** Running Claude/GPT headless on a *subscription* works in that vendor's own client, but the three eval harnesses (Pi, Qwen-Code, Goose) expect **API keys**, not subscription **OAuth** — subscription auth is generally tied to the vendor's own tool. So "frontier on my subscription *inside a harness*" is not assumed to work in v1 (unverified per-harness; do not bank on it). If a harness turns out to support it, it's an additive backend later — the reference bar does not depend on it.

**Cost representation decision (a).** Because preferred backends are subscription-flat, there is **no clean per-run dollar cost**; per-run dollars are tracked only on the non-default metered path. The daily-driver comparison rests on **pass-rate + tok/s** (already collected); cost collapses to coarse context (`backend_type` + which subscription tier / does it fit quota) — which is genuinely all a flat-subscription world offers. A *notional* token × price figure was rejected: baking a partly-fictional dollar number into an append-only log invites future misreading.

---

## Acceptance Examples

- AE1. **Covers R2, R12.** Given a sweep of 2 models × 3 harnesses, when Goose errors on one task with model A, the remaining combinations still run and the log shows the Goose/model-A failure with its reason.
- AE2. **Covers R5, R11.** Given one local model (Ollama) and one cloud model configured, when both run the coding pack, the report shows tok/s and memory for the local model and dollar cost for the cloud model in the same table.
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
- No web UI or dashboard — CLI report output only.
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
- Pi, Qwen-Code, and Goose are installable and runnable headless on macOS/Apple Silicon — **smoke-tested against Ollama (qwen3.6-35b-a3b) on 2026-07-17; all three passed** an agentic file-write task. Adapter-relevant config discovered: Pi needs a `~/.pi/agent/models.json` provider entry (`--provider ollama --model <tag> -p`); Qwen-Code uses `OPENAI_BASE_URL`/`OPENAI_API_KEY`/`OPENAI_MODEL` env vars and needs `--yolo` for headless tool execution; Goose uses `GOOSE_PROVIDER=ollama GOOSE_MODEL=<tag>` env vars with `goose run -t`. Caveat from the Pi run: the agent wrote its file to a self-invented sibling directory rather than the cwd — graders must assert against the workspace filesystem, never the transcript, and R3's isolation is load-bearing.
- Goose's headless mode is non-interactive (a single initial prompt, no follow-up user messages) but still agentic — the model executes multi-step tool calls until done. Confirm this at the harness smoke-test: if Goose truly allowed only one model turn, the coding pack would be infeasible on it.
- The reference repo has **no license** (verified 2026-07-17: no LICENSE file, no README statement — default copyright applies). Task content and grading scripts must NOT be copied verbatim. Working decision: write original tasks and graders inspired by the repo's *structure* (5 small agent tasks, deterministic grading, speed/memory bench, tool-reasoning bench) — the ideas aren't copyrightable, the expression is, and authoring graders is part of the learning goal anyway.
- Cloud-model evaluation uses subscription-flat backends by preference (Ollama Cloud verified 2026-07-17; subscription-headless frontier where a harness supports it — uncertain, see "Cloud backends & cost"), so per-run dollar cost is generally not tracked. A genuinely-metered API key path remains possible but is not the default.

---

## Outstanding Questions

### Deferred to Planning

- ~~[Affects R6][Technical] Exact grading mechanism per coding task~~ — RESOLVED 2026-07-17: behavioral grading (run the code) with hand-written assertion tests, stdlib-only Python, against a declared artifact path. Full detail in the new "Grading mechanism" section below.
- ~~[Affects R3][Technical] How harness runs are sandboxed (temp dirs vs. git worktrees) and how per-run token counts are extracted~~ — RESOLVED 2026-07-17: fresh system-temp dir per run (keep-on-fail); metrics via a logging proxy in front of Ollama, sequential runs. Full detail in the new "Isolation & metrics" section below.
- ~~[Affects R9][Technical] Log storage format (single CSV vs. SQLite)~~ — RESOLVED 2026-07-17: single append-only **CSV** with aggregation in code. Full rule and schema in the new "Results log format" section below.
- [Affects R7][Needs research] Whether the reference repo's benchmark scripts run as-is against the current Ollama API version or need touch-ups.
- ~~[Affects R11][Technical] Cost computation source for cloud models~~ — RESOLVED 2026-07-17: preferred cloud backends are subscription-flat (Ollama Cloud; subscription-headless frontier where feasible), so there is no clean per-run dollar cost — `cost_usd` is populated only on genuinely-metered runs; comparison rests on pass-rate + tok/s. Full detail in the new "Cloud backends & cost" section.

## Deferred / Open Questions

### From 2026-07-16 review

- **~~Daily-driver decision undefined when harness rankings disagree~~** — RESOLVED 2026-07-17: the question dissolved once it was established that no incumbent daily harness exists — the choice is a (model, harness) *pair*, so no harness's numbers need to govern. Full decision rule now lives in Key Flows / F2. (Original issue: with three deliberately different harnesses, Model A can win in Goose while Model B wins in Pi, and F2 gave no rule for which harness's numbers govern the choice.)

  <!-- dedup-key: section="key flows f2 success criteria" title="dailydriver decision undefined when harness rankings disagree" evidence="Outcome: A defensible, numbers-backed model choice." -->

