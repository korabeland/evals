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

---

## Requirements

**Eval execution**

- R1. A single CLI command runs a task-pack against a chosen (model, harness) combination.
- R2. Any subset of the model × harness × task-pack matrix can be run — one model on one harness on one task is as valid as a full sweep. A full sweep is a choice, never the only mode.
- R3. Harness runs are headless/non-interactive, and each coding task executes in an isolated workspace so runs can't contaminate each other or the host project.
- R4. v1 supports three harnesses: Pi, Qwen-Code, and Goose. The harness is a first-class configurable dimension — adding a fourth harness later should mainly mean writing new harness-specific glue, not reworking the runner or task-packs. This is a directional design goal, not a hard v1 acceptance test; proving a zero-touch plugin interface up front is exactly the framework-building R13 warns against.
- R5. Models can be served locally (Ollama) or by a cloud API; which backend a model uses is part of that model's configuration, not a global mode.
- R14. The runner supports N repetitions per (model, harness, task) cell (default 1). Each repetition logs its own record with a repetition index, and the report aggregates pass rate across repetitions (e.g., 3/5 trials) rather than implying a single binary verdict per cell — five single-run pass/fail tasks cannot statistically separate close models.

**Task content (v1)**

- R6. A coding task-pack of five small tasks modeled on (but not copied from — see license note in Dependencies) the reference repo's agent-problem-pack, each with deterministic pass/fail grading.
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
| Performance / cost | `prompt_tokens`, `completion_tokens`, `total_tokens` (split so the speed bench's prefill-vs-decode fits without new columns), `wall_time_s`, `prefill_tokens_per_sec`, `decode_tokens_per_sec` (local), `peak_memory_mb` (local), `cost_usd` (cloud) |
| Benchmark / ops | `condition` (generic slot for the speed bench's prompt-size sweep, e.g. `prompt_size=512`; blank for coding tasks), `notes` (free text; also where a hand-correction is annotated) |

Deliberately excluded as first-class columns: the sampling long-tail (top_p, top_k, repeat_penalty, …) and per-tool-call detail — recorded compactly in `sampling_params` when varied, kept out of the eyeball-able core otherwise. `temperature` and `thinking` were promoted to columns (2026-07-17) because they're the two dials you'd actually sweep and filter the report by.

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
- Claude Code and Hermes Agent as harnesses — deliberately dropped for v1 based on research (Claude Code: ~29k-token request overhead and no native local-endpoint path; Hermes: no small-model accommodation its peers lack). Both can be added later via R4.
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
- Cloud-model evaluation requires API keys for the relevant providers; cost tracking assumes providers report or allow computing per-run token costs.

---

## Outstanding Questions

### Deferred to Planning

- [Affects R6][Technical] Exact grading mechanism per coding task (script-based assertion vs. output diffing) — the reference repo's graders are the starting point.
- [Affects R3][Technical] How harness runs are sandboxed (temp dirs vs. git worktrees) and how per-run token counts are extracted from each harness's output.
- ~~[Affects R9][Technical] Log storage format (single CSV vs. SQLite)~~ — RESOLVED 2026-07-17: single append-only **CSV** with aggregation in code. Full rule and schema in the new "Results log format" section below.
- [Affects R7][Needs research] Whether the reference repo's benchmark scripts run as-is against the current Ollama API version or need touch-ups.
- [Affects R11][Technical] Cost computation source for cloud models (provider usage APIs vs. token-count × price-table).

## Deferred / Open Questions

### From 2026-07-16 review

- **~~Daily-driver decision undefined when harness rankings disagree~~** — RESOLVED 2026-07-17: the question dissolved once it was established that no incumbent daily harness exists — the choice is a (model, harness) *pair*, so no harness's numbers need to govern. Full decision rule now lives in Key Flows / F2. (Original issue: with three deliberately different harnesses, Model A can win in Goose while Model B wins in Pi, and F2 gave no rule for which harness's numbers govern the choice.)

  <!-- dedup-key: section="key flows f2 success criteria" title="dailydriver decision undefined when harness rankings disagree" evidence="Outcome: A defensible, numbers-backed model choice." -->

