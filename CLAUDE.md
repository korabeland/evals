# On-Device Local Model Eval Suite

A personal CLI eval suite for benchmarking models — local (Ollama) and cloud APIs — on coding-agent tasks, run headless through multiple agent harnesses. v1 is built and live-verified: runner, three harness adapters (Pi/Qwen-Code/Goose), the `coding-python` task-pack, proxy-based metrics, direct-call benches, Ollama Cloud reference bar, append-only results log, and the report command (see git log for the U1–U10 + review commits).

**Before substantive work, read** `docs/brainstorms/2026-07-16-local-model-eval-suite-requirements.md`.

## Status of the requirements doc

The doc is a living draft, not a contract. It captures current-best-thinking and is expected to evolve — Korab plans further refinement to match the initial vision. When decisions change during implementation or tinkering, update the doc to match rather than letting it rot; but don't block work on doc conformance.

## Load-bearing design rules

- **Task-packs are harness-neutral.** Any harness-specific prompt shaping lives in that harness's adapter, never in the task-pack — otherwise cross-harness comparison is contaminated.
- **Task prompts are director-quality, not casual human asks.** The daily-driver combo is directed by a frontier model in real use, so prompts are written precise, unambiguous, with explicit artifact contracts. Never "simplify" them back to vague human phrasing — it breaks the eval's realism (see the doc's "Usage model" note).
- **The results log is append-only.** Never rewrite, migrate, or destructively edit historical rows.
- **Plain over framework.** This is a learning project; the owner must be able to read the whole thing end-to-end. Prefer fewer, plainer components. Zero-touch extensibility is a directional goal, not an acceptance test.

## Communication

- Use conversational plain English where possible — explanations should help Korab build a mental model of how the eval suite works, not just report what was done.

## Environment

- Models served locally via Ollama on an Apple Silicon Mac; cloud API models are also eval targets.
- Ollama runs two engines (verified 2026-07-17): MLX (format `safetensors`, nvfp4/int4 quants) and llama.cpp (`gguf`). **Prefer MLX builds** when a model has both. Two models are pinned Forever in GPU (`qwen3.6-35b-a3b:latest` 22 GB + `qwen3.5-9b:latest` 8.2 GB, both MLX) — eval measurements of other models run alongside that ~30 GB residency; check `ollama ps` when memory numbers matter.
- Memory budget: 48 GB MacBook Pro (M5 Pro); GPU wired budget ≈ 36 GB (stock 75% default). After the ~28 GB of pins, only ~4-8 GB headroom — models bigger than that need a pinned model stopped first (coordinate with the owning project; never auto-unpin). The runner's `_memory_preflight` warns when a requested local model won't fit.
- v1 harnesses: Pi, Qwen-Code, and Goose — all run headless via their adapters in `harnesses/` (invocation details in the workflow-state note below).

## Current workflow state (update as things progress)

- 2026-08-07: **DAILY DRIVER DECIDED — `qwen3.6-35b-a3b` × Pi.** First full sweep (120 rows) + N=5 close-call tiebreak (50 rows). Final local ranking at N=8 for the contenders: 35B×pi **39/40 (98%), 73.4 tok/s** · 35B×qwen-code 38/40 (95%), 64.1 · 35B×goose 13/15 (87%) · 9B×goose 13/15 (87%) · 9B×pi 12/15 (80%) · 9B×qwen-code 12/15 (80%). Pi leads on both criteria, though the pass-rate gap is 1 run in 40 (noise) — the robust separator is the 14% speed lead, consistent across 40 runs (stdev ≈2). Cloud reference bar: `gpt-oss:120b-cloud`×pi 15/15, 115 tok/s — the local pick is 2 points behind the cloud bar on quality and ~36% slower, i.e. genuinely viable. **Rule-flaw noted:** F2's close-call trigger fires whenever two cells are within 20 points, *including after* the prescribed N=5 re-run, so the report keeps advising a re-run that has already happened; the trigger needs an "already satisfied at N≥5" exit or it loops forever. Findings: (1) the 35B MoE beats the 9B on both quality and speed (~73 vs ~41 tok/s — only ~3B params active per token), and matches the 120B cloud bar on pass rate; (2) harness choice mattered hugely for the 9B (80–87%) but barely for the 35B (87–100%) — a stronger model turns harness choice into a speed decision; (3) **cloud sweeps are order-dependent** — Qwen-Code burned ~1.9M tokens (one run hit 423k) and exhausted the shared Ollama Cloud session quota, starving the Goose cell that ran after it, so cloud/goose×{multi_step,write_tests} still needs a re-run. Sequence cloud cells cheapest-first, or expect the last cell to be starved.
- 2026-07-19: v1 implementation COMPLETE on `feat/eval-suite-v1` — all plan units (U1–U10) built, simplify pass + Tier 2 code review applied (146 tests green), live-verified end-to-end (3 harnesses, full pack, benches, Ollama Cloud). Plan: `docs/plans/2026-07-17-001-feat-local-model-eval-suite-plan.md`.
- Harnesses smoke-tested against Ollama 2026-07-17: all three pass. Pi needs `~/.pi/agent/models.json` (exists) + `--provider ollama -p`; Qwen-Code needs `OPENAI_*` env vars + `--yolo`; Goose needs `GOOSE_PROVIDER`/`GOOSE_MODEL` env vars + `goose run -t`. Pi/Qwen binaries live in `~/.hermes/node/bin` (npm global prefix, not on default PATH); Goose in `/opt/homebrew/bin`.
- Resolved 2026-07-17: the daily-driver choice is a (model, harness) pair — best local cell wins, pass rate ranks, tok/s tiebreaks; full rule in the requirements doc's F2.
- License verified 2026-07-17: rasbt/local-coding-agent-evals has NO license — write original tasks/graders modeled on its structure, never copy content (see doc's Dependencies).
- Resolved 2026-07-17: results log is a single append-only CSV, aggregation in code (not SQL), fixed wide schema with blank cells for N/A; full column list in the doc's "Results log format" section. Append-only carve-out: hand-fixing demonstrably-wrong rows is allowed, editing legitimate outcomes is not.
- Resolved 2026-07-17: grading is behavioral (run the code) with hand-written assertion tests, stdlib-only Python (`coding-python` pack), against a declared artifact path; grader checks the filesystem, never the transcript. status=error means infra-invalid (re-run), status=fail means model didn't deliver (failure_reason: wrong_answer/no_artifact/timeout/crash). Full detail in the doc's "Grading mechanism" section. Known deferred gap: stdlib-only doesn't test real-world library API knowledge — a future library pack (pinned deps, R8) covers that.
- Resolved 2026-07-17: isolation = fresh system-temp dir per run, keep-on-fail (delete on pass, keep + log path on fail). Metrics via a thin logging proxy in front of Ollama (harness-neutral by construction; harnesses point base-URL/host at it) — NOT per-harness output parsing. Runs execute sequentially (parallel would confound tok/s + memory via GPU contention). tok/s = proxy-measured end-to-end wall-clock throughput, one uniform definition across harnesses. Full detail in the doc's "Isolation & metrics" section.
- Resolved 2026-07-17: the five v1 coding tasks are specced — create · implement · edit · write-tests (mutation-graded) · multi-step; calibrated hybrid (floor→ceiling), five as an empirically-grown starting point. Prompts are director-quality because a frontier model orchestrates the combo in real use (see doc's "Coding task-pack" + "Usage model"). No frontier in the v1 eval loop.
- Resolved 2026-07-17: cloud/cost (R11). Preferred backends are subscription-flat, so no per-run dollar cost — cost_usd only on the non-default metered path; comparison rests on pass-rate + tok/s. Ollama Cloud (verified: same API as local → same proxy/metrics, subscription pricing) is the v1 reference-bar path and hosts the big open models. Proprietary frontier via subscription-headless is DEFERRED — the three harnesses expect API keys, not subscription OAuth. See doc's "Cloud backends & cost".
- Known deferred items (from review, recorded in the plan/PR): anchor-50 review findings (subprocess env-secret scrub, gzip Accept-Encoding handling, multi-line-quoted-field schema evolution, `backend` field validation); future library pack (pinned deps); proprietary-frontier-via-subscription harness path.

## Conventions

- **Python**: ≥ 3.11 required (`tomllib`); this machine uses miniforge base `python3` (3.13). Runtime code is stdlib-only; pytest is dev-only.
- **Tests**: `python3 -m pytest tests/` from the repo root (pytest runner, `tests/test_*.py`).
- **Run an eval**: `python3 cli.py run --model <name> --harness <pi|qwen-code|goose> --pack coding-python [--task <id>] [--reps N]` — model names come from `models.toml`.
- **Benches**: `python3 cli.py bench speed --model <name>` / `bench tool --model <name>`.
- **Report**: `python3 cli.py report [--pack ID] [--since DATE] [--until DATE] [--format table|json]`.
- **Layout**: flat modules at root (`cli.py`, `runner.py`, `proxy.py`, `grading.py`, `resultslog.py`, `report.py`, `config.py`, `ollamaapi.py`, `workspace.py`) + `harnesses/` (adapters), `tasks/<pack>/<task>/` (task.toml + prompt.md + grade.py, self-contained), `benches/`, `tests/`.
- **Adding a model**: one table in `models.toml` (quote keys containing dots). **Adding a harness**: adapter module in `harnesses/` + one entry in `config.HARNESSES`. **Adding a task**: new self-contained dir under the pack — never reference harness names inside `tasks/` (a structural test enforces this).
- **Results log**: `results.csv` at repo root, append-only, committed to git.
