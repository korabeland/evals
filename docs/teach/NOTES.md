# Teaching Notes

## Preferences (carried from global CLAUDE.md + memory)

- Lead with the answer. Terse, direct, no build-up.
- Plain English over jargon-stacking, even for technical material.
- Responds well to grilling and concrete examples (see `korab-learning-style` memory).
- Wants top-3 option sets rather than exhaustive surveys.
- Docs are living drafts, not contracts.

## Workspace decisions

- 2026-07-19: Teaching files live in `docs/teach/` (not repo root) — keeps the
  suite's root clean and versions the learning next to the code it describes.
- Lessons cite `file:line` against the real source. When the code changes, lesson
  line numbers rot — treat citations as of the commit noted in each lesson footer.

## Planned lesson arc (revise as understanding lands)

1. **Anatomy of one cell** — the atomic unit; read a `results.csv` row. ✅ written
2. **The proxy** — why measurement sits outside the harness; what it does and doesn't compute.
3. **tok/s, honestly** — the prefill/decode split, the TTFB≈TTFT approximation, the burst fallback.
4. **fail vs error** — the outcome taxonomy and why it changes rankings.
5. **Behavioural grading + mutation grading** — the filesystem-not-transcript rule.
6. **The three seams** — adding a model / a task / a harness.
7. **Patterns to steal** — what generalises to future benchmark work.

## Open questions to grill on later

- Can Korab defend *why* runs are sequential, unprompted?
- Does he spot that `wall_time_s` is a **sum of per-call durations**, not elapsed sweep time?
- Would he catch the harness-neutrality violation if a task prompt mentioned a harness?
