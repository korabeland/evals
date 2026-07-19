# Mission: The on-device local model eval suite

## Why

Korab directed this suite into existence — the intent, the design decisions, the
constraints — but an agent typed the code, and he does not read code. The goal is
therefore **not** to become the person who writes it. It is to become the person
who can **judge** it: operate the suite, trust or distrust its numbers on sound
grounds, and direct its extension precisely enough that an agent builds the right
thing and he can tell whether it did.

Downstream of that is the real decision the suite exists to make: **which
(model, harness) pair becomes the daily driver on this machine.**

## Success looks like

- Reads a line of his results file cold and can say what every column means and how
  it was measured.
- Sees a speed figure and can say whether it's trustworthy or an artifact — burst
  delivery, a memory-starved GPU, a blended fallback rate.
- Can explain why a run came out *didn't deliver* rather than *didn't run*, and why
  that distinction changes the ranking.
- Runs a sweep and interprets the report end-to-end, arriving at a defensible
  daily-driver call.
- **Specifies a new task well enough for an agent to build it** — what capability it
  probes, what the model must produce, what counts as passing, and why it must never
  mention a harness — then reviews the result and spots it if it's wrong.
- Can name the transferable patterns (measuring outside the thing being measured,
  grading by consequence, keep-on-fail, append-only logging) and say when to reach
  for them in a future project.

## Constraints

- **Not a coder** — no Python, shell, config formats, or any other language.
  Lessons are language-free: analogy, diagram and behaviour, never source.
  See `learning-records/0001`.
- The suite already exists and is live-verified — this is reverse-learning from a
  working system, not building up from scratch.
- Extension happens by directing an agent or collaborating with one. Judgement and
  specification are his job; typing is not.
- Prefers being grilled and given concrete examples over abstract explanation.

## Out of scope

- Writing code, in any language. Permanently, by choice.
- Ollama / MLX internals below the level of "it serves models at an address".
- How Pi, Qwen-Code or Goose work inside.
- Statistical rigour of benchmarking (sample sizes, confidence) — revisit once the
  mechanism is owned.
