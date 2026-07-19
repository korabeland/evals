# Mission: The on-device local model eval suite

## Why

Korab directed this suite into existence — the intent, the design decisions, the
constraints — but an agent typed most of the ~2,400 lines. The goal is to close
that gap: to own the codebase the way an author owns it, so the suite can be
operated, trusted, and extended without an agent in the loop. Downstream of that
is a real decision it exists to make: **which (model, harness) pair becomes the
daily driver on this machine.**

## Success looks like

- Reads a row of `results.csv` cold and can say what every non-obvious column means
  and how it was measured.
- Can look at a `decode_tokens_per_sec` number and say whether it's trustworthy or
  an artifact (burst delivery, GPU thrash, blended fallback).
- Can explain why a given run came out `fail` vs `error`, and why that distinction
  changes the ranking.
- Adds a new task to `coding-python` solo — writes the `task.toml`, the prompt, and
  a behavioural `grade.py` — without breaking harness-neutrality.
- Adds a fourth harness adapter solo, knowing exactly which seams it must satisfy.
- Can name the transferable patterns (proxy-based neutral measurement, mutation
  grading, keep-on-fail isolation, append-only logging) and say when to reach for
  them in a future benchmarking project.

## Constraints

- The code already exists and is live-verified — this is reverse-learning from a
  working system, not building up from scratch.
- Learning-first project: "plain over framework" is a design rule, so lessons
  should reinforce reading the whole thing end-to-end.
- Prefers being grilled and given concrete examples over abstract explanation.
- Lessons must cite the real code at `file:line` — no hand-wavy paraphrase.

## Out of scope

- Ollama / MLX / llama.cpp internals below the API boundary.
- Agent-harness internals (how Pi, Qwen-Code, or Goose work inside).
- Statistical rigour of benchmarking (sample sizes, confidence intervals) — later,
  once the mechanism is owned.
