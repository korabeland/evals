# On-Device Local Model Eval Suite

A personal CLI eval suite for benchmarking models — local (Ollama) and cloud APIs — on coding-agent tasks, run headless through multiple agent harnesses. Greenfield: no code yet.

**Before substantive work, read** `docs/brainstorms/2026-07-16-local-model-eval-suite-requirements.md`.

## Status of the requirements doc

The doc is a living draft, not a contract. It captures current-best-thinking and is expected to evolve — Korab plans further refinement to match the initial vision. When decisions change during implementation or tinkering, update the doc to match rather than letting it rot; but don't block work on doc conformance.

## Load-bearing design rules

- **Task-packs are harness-neutral.** Any harness-specific prompt shaping lives in that harness's adapter, never in the task-pack — otherwise cross-harness comparison is contaminated.
- **The results log is append-only.** Never rewrite, migrate, or destructively edit historical rows.
- **Plain over framework.** This is a learning project; the owner must be able to read the whole thing end-to-end. Prefer fewer, plainer components. Zero-touch extensibility is a directional goal, not an acceptance test.

## Communication

- Use conversational plain English where possible — explanations should help Korab build a mental model of how the eval suite works, not just report what was done.

## Environment

- Models served locally via Ollama on an Apple Silicon Mac; cloud API models are also eval targets.
- v1 harnesses: Pi (`--rpc`), Qwen-Code (`-p`), Goose (headless mode) — all run headless. None smoke-tested on this machine yet.

## Current workflow state (update as things progress)

- Next step: `/ce-plan` from the requirements doc.
- Smoke-test all three harnesses against Ollama **before** designing the adapter interface.
- Resolved 2026-07-17: the daily-driver choice is a (model, harness) pair — best local cell wins, pass rate ranks, tok/s tiebreaks; full rule in the requirements doc's F2.
- Verify the license of rasbt/local-coding-agent-evals before adapting its task content.

## Conventions

- Test commands, directory layout, and run instructions get added here the moment they exist — not before.
