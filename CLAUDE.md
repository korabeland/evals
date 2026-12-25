# On-Device Local Model Eval Suite

A personal CLI eval suite for benchmarking models — local (Ollama) and cloud APIs — on coding-agent tasks, run headless through multiple agent harnesses. The current build supports six harness adapters (Pi/Qwen-Code/Goose/Claude Code/OpenCode/mini-swe-agent), coding-python version 2, the coding-python-ladder pack (see [the ladder guide](docs/ladder-build.md)), and playground-build packs (see [the pack guide](docs/playground-build.md)), proxy-based metrics, direct-call benches, Ollama Cloud reference bar, append-only results log, and the report command (see git log for the U1–U10 + review commits).

**The suite answered its founding question** on 2026-08-08, and newer models have since replaced that answer. The series log holds the current comparisons, and pascal-setup holds the model Pascal uses. It is now a standing instrument: re-run it when a new model lands, a harness updates, or the resident model changes.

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
- Ollama runs two engines (verified 2026-07-17): MLX (format `safetensors`, nvfp4/int4 quants) and llama.cpp (`gguf`). **Prefer MLX builds** when a model has both. By day Pascal’s own model stays loaded, and Nightshift clears it for the night window. Check `ollama ps` when memory numbers matter.
- Memory budget: 48 GB MacBook Pro (M5 Pro); GPU wired budget ≈ 36 GB (stock 75% default). By day Pascal’s model uses most of that, so run a large model only at night. Never unload Pascal’s model to make room. The runner's `_memory_preflight` warns when a requested local model won't fit.
- Harness invocation and isolation are documented in `docs/ladder-build.md`. Claude Code points `ANTHROPIC_BASE_URL` at the logging proxy; its adapter scrubs `ANTHROPIC_API_KEY` and isolates `CLAUDE_CONFIG_DIR`, both correctness-critical, see the 2026-08-07 note.

## Current workflow state (update as things progress)

- 2026-08-15: **Harness binary paths moved to `~/.local/bin`.** Pi and Qwen-Code adapters pinned `~/.hermes/node/bin/<tool>`, which was npm's global target only by accident: Hermes ships its own private Node at `~/.hermes/node`, and its installer is meant to write `~/.hermes/node/etc/npmrc` redirecting global installs to `~/.local`, but that file was missing. Per the Hermes installer's own comment, `~/.hermes/node/bin` is **wiped on every Node upgrade**, so both harnesses were one `hermes update` away from silently losing their binaries. The npmrc was restored and all nine global packages reinstalled at identical versions into `~/.local`; `BINARY` in `harnesses/pi.py` and `harnesses/qwen_code.py` now points there, matching what `claude_code.py` already did. Stale duplicates under `~/.hermes/node` were then removed. If a harness ever reports a missing binary, check `command -v pi` before assuming an adapter bug.

- 2026-08-08: **Cloud reference bar COMPLETE.** Re-ran the cloud×goose cell starved by the shared quota on 08-07 (multi_step + write_tests, 3 reps each) — run alone, no competing cell, all 6 passed with zero rate-limiting. Cell is now **16/16 (100%), 102.5 tok/s**; every task/rep covered. Full bar: cloud×pi 15/15 · cloud×goose 16/16 · cloud×qwen-code 14/15. **Trend worth keeping:** harness choice matters less the stronger the model — 9B spans 80–87%, 35B spans 87–100%, 120B spans 93–100%. Current advisory behavior is documented in `docs/ladder-build.md`.
- 2026-08-07: **FOURTH HARNESS — Claude Code** (merged to main). Ollama serves an Anthropic-compat `/v1/messages`, so no translation layer is needed; the proxy learned Anthropic's `input_tokens`/`output_tokens` names (its existing last-count-wins scan already picks the final `message_delta`, since `message_start` nests its usage). Adapter **scrubs `ANTHROPIC_API_KEY`** + Bedrock/Vertex switches — a stray credential would silently benchmark a hosted frontier model into the append-only log — and **isolates `CLAUDE_CONFIG_DIR`**: without it Claude Code loads the user's global CLAUDE.md + MCP servers, measured 38,168 vs 23,167 input tokens on a trivial prompt (~15k of prompt shaping the other three never get). Result at N=3: **14/15 (93%), 65.6 tok/s** — 3rd of four local harnesses, ahead of Goose. Its one miss was the 600s *agent* cap (distinct from the task's grader timeout), on a run that pushed 844k prompt tokens. **Cost is speed, not accuracy:** mean 162s/task vs Pi's 43s (~4×), while decode is comparable (65.6 vs 73.4). Measured prefill throughput is ~9× lower (2,482 vs 23,213 tok/s) — **cause unverified**: the obvious cache-reuse hypothesis was tested and did NOT hold (the Anthropic endpoint caches fine, 2.36s cold → 0.16s warm). Don't repeat the cache explanation as fact.
- 2026-08-07: **DAILY DRIVER DECIDED — `qwen3.6-35b-a3b` × Pi.** First full sweep (120 rows) + N=5 close-call tiebreak (50 rows). Final local ranking at N=8 for the contenders: 35B×pi **39/40 (98%), 73.4 tok/s** · 35B×qwen-code 38/40 (95%), 64.1 · 35B×goose 13/15 (87%) · 9B×goose 13/15 (87%) · 9B×pi 12/15 (80%) · 9B×qwen-code 12/15 (80%). Pi leads on both criteria, though the pass-rate gap is 1 run in 40 (noise) — the robust separator is the 14% speed lead, consistent across 40 runs (stdev ≈2). Cloud reference bar: `gpt-oss:120b-cloud`×pi 15/15, 115 tok/s — the local pick is 2 points behind the cloud bar on quality and ~36% slower, i.e. genuinely viable. Findings: (1) the 35B MoE beats the 9B on both quality and speed (~73 vs ~41 tok/s — only ~3B params active per token), and matches the 120B cloud bar on pass rate; (2) harness choice mattered hugely for the 9B (80–87%) but barely for the 35B (87–100%) — a stronger model turns harness choice into a speed decision; (3) **cloud sweeps are order-dependent** — Qwen-Code burned ~1.9M tokens (one run hit 423k) and exhausted the shared Ollama Cloud session quota, starving the Goose cell that ran after it, so cloud/goose×{multi_step,write_tests} required the re-run recorded on 2026-08-08. Sequence cloud cells cheapest-first, or expect the last cell to be starved.
- 2026-07-19: v1 implementation COMPLETE on `feat/eval-suite-v1` — all plan units (U1–U10) built, simplify pass + Tier 2 code review applied (146 tests green), live-verified end-to-end (3 harnesses, full pack, benches, Ollama Cloud). Plan: `docs/plans/2026-07-17-001-feat-local-model-eval-suite-plan.md`.
- Harnesses smoke-tested against Ollama 2026-07-17: all three pass. The current Pi adapter uses .runtime/pi/models.json and --provider eval-proxy -p with pinned discovery/tool/thinking flags; Qwen-Code needs `OPENAI_*` env vars + `--yolo`; Goose needs `GOOSE_PROVIDER`/`GOOSE_MODEL` env vars + `goose run -t`. Pi/Qwen binaries live in `~/.local/bin` (npm global prefix, on default PATH; see the 2026-08-15 note); Goose in `/opt/homebrew/bin`.
- Resolved 2026-07-17: the daily-driver choice is a (model, harness) pair; the current ranking rule lives in the requirements doc's F2.
- License verified 2026-07-17: rasbt/local-coding-agent-evals has NO license — write original tasks/graders modeled on its structure, never copy content (see doc's Dependencies).
- Resolved 2026-07-17: result streams use append-only CSV files, with aggregation in code and a fixed wide schema; the requirements doc's "Results log format" section owns the details. The [aid guide](docs/aids.md) documents the separate file for aided rows.
- Resolved 2026-07-17: grading is behavioral (run the code) with hand-written assertion tests, stdlib-only Python (`coding-python` pack), against a declared artifact path; grader checks the filesystem, never the transcript. status=error means infra-invalid (re-run), status=fail means model didn't deliver (failure_reason: wrong_answer/no_artifact/no_tool_calls/timeout/crash). Full detail in the doc's "Grading mechanism" section. Known deferred gap: stdlib-only doesn't test real-world library API knowledge — a future library pack (pinned deps, R8) covers that.
- Resolved 2026-07-17, updated 2026-11-10: sandbox and metric definitions live in the requirements doc's "Isolation & metrics" section. See its tok/s definition for the separate native Ollama speed field and the end-to-end harness metric.
- Resolved 2026-07-17: the five v1 coding tasks are specced — create · implement · edit · write-tests (mutation-graded) · multi-step; calibrated hybrid (floor→ceiling), five as an empirically-grown starting point. Prompts are director-quality because a frontier model orchestrates the combo in real use (see doc's "Coding task-pack" + "Usage model"). No frontier in the v1 eval loop.
- Resolved 2026-07-17: cloud/cost (R11). See the requirements doc's "Cloud backends & cost" for cost interpretation and the linked execution policy.
- Known deferred items (from review, recorded in the plan/PR): anchor-50 review findings (subprocess env-secret scrub, gzip Accept-Encoding handling, multi-line-quoted-field schema evolution); future library pack (pinned deps); proprietary-frontier-via-subscription harness path.

## Conventions

- **Python**: ≥ 3.11 required (`tomllib`); this machine uses miniforge base `python3` (3.13). The primary runner is stdlib-only; password grading requires pytest, and mini-swe-agent uses `requirements-mini.txt`.
- **Tests**: `/opt/homebrew/Caskroom/miniforge/base/bin/python3 -m pytest tests/` from the repo root (pytest runner, `tests/test_*.py`).
- **Run an eval**: `python3 cli.py run --model <name> --harness <harness> --pack coding-python [--task <id>] [--reps N]` — model names come from `models.toml`.
- **Benches**: `python3 cli.py bench speed --model <name>` / `bench tool --model <name>`.
- **Report**: `python3 cli.py report [--pack ID] [--since DATE] [--until DATE] [--format table|json]`.
- **Scorecard page**: `python3 cli.py view [--results PATH] [--out PATH] [--no-open]` writes `artifacts/scorecard.html` and opens it. Runs committed to the repository are the published results; every other saved run is the person's own, and the two are never added together. Which runs share a score is decided in one place, `report.group_by_setup`, for the page and the report.
- **Layout**: flat modules at root (`cli.py`, `runner.py`, `proxy.py`, `grading.py`, `resultslog.py`, `report.py`, `viewer.py` + `viewer.html`, `config.py`, `ollamaapi.py`, `workspace.py`, `publish_results.py`, `night_results.py`) + `harnesses/` (adapters), `tasks/<pack>/<task>/` (task.toml + prompt.md + grade.py, self-contained), `benches/`, `tests/`.
- **Harnesses**: pi · qwen-code · goose · claude-code · opencode · mini-swe-agent (6 registered).
- **Adding a model**: one table in `models.toml` (quote keys containing dots). **Adding a harness**: adapter module in `harnesses/` + one entry in `config.HARNESSES`. **Adding a task**: new self-contained dir under the pack — never reference harness names inside `tasks/`.
- **Results log**: baseline task-pack results use `results.csv`; aided rows use the separate file documented in the [aid guide](docs/aids.md). v1 rows stay frozen in `results-archive-v1.csv`. The publish command also collects night-folder rows ([nightly results guide](docs/nightly-results.md#results-from-the-night-folder)).

## Test series and results
- Run only a named series that states its decision, the evidence that settles it and a stopping point. The log is ~/ai-workstation/lab-nights/series.md.
- Test an added skill or tool as a separate condition, never mixed into a baseline.
- A new grade goes into a report, never over an old results row.
- Keep Playground results and notes separate from the original evals results.
- If a browser-graded set fails with "animation not observed", copy its failed pages out of the temporary folder that morning. macOS deletes them after about three days.

## Before submitting a night job
- By day, confirm the model is installed and the command accepts its options, using --task zz-no-such-task.
- Use the full path to Python, and start each job in the folder that holds its own copy of the suite.
- Submit from the live nightshift folder with python3 -m nightshift.submit <job.toml>, one second apart, after 6:30 AM Eastern.
- Put jobs with long time limits first. Start no Qwen 4 job before 10:05 PM.
- Update that copy only when no open series depends on its grader.
- Clean up leftover browser or grading processes one by one. Never use a broad kill command.
