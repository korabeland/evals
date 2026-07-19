# Korab does not read Python

Disclosed 2026-07-19, immediately after lesson 1. He directed the eval suite's
design and can reason about its behaviour, but cannot read the source. Lesson 1's
structure and level landed well ("lesson was good") — the failure was specific:
`file:line` citations and inline code spans were unreadable, so a large share of
the lesson's evidence was decoration he had to take on trust.

**Why this matters more than a normal gap:** the project's own design rule in
CLAUDE.md is "plain over framework — the owner must be able to read the whole
thing end-to-end." That rule is currently unmet, and no amount of architectural
explanation fixes it. It also blocks the `extend it solo` strand of
[[MISSION.md]] outright — adding a task means writing `grade.py`, adding a
harness means writing an adapter. Both are Python.

**Implications for teaching:**
- Never cite `file:line` as evidence again without showing and unpacking the code.
- Architecture lessons (the proxy, the taxonomy, isolation) can proceed language-free.
- Anything touching `extend it solo` must wait for, or carry, Python literacy.
- Calibrate against what he *can* read — established separately; do not assume
  transfer from any other language until confirmed.
