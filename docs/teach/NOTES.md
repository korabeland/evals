# Teaching Notes

## HARD CONSTRAINT — read this first

**Korab is not a coder.** Not Python, and not shell, config formats, HTML, or any
other language (established 2026-07-19, see `learning-records/0001`). Every lesson
is **language-free**:

- No source code, no `file:line` citations, no "as you can see in X.py".
- Mechanisms are taught through analogy + diagram + behaviour.
- The only literal strings allowed are things he will *see in his results file* or
  *type on the command line* — and those are styled as data, not code.
- Citing a line number as evidence is worse than useless: it looks like proof and
  isn't readable, so it just asks him to take the claim on trust.

Lesson 1 broke this rule and still landed ("lesson was good") — the structure and
level are right, so **keep the format, drop the code**.

## Preferences (carried from global CLAUDE.md + memory)

- Lead with the answer. Terse, direct, no build-up.
- Plain English over jargon-stacking.
- Responds well to grilling and concrete examples (`korab-learning-style` memory).
- Top-3 option sets rather than exhaustive surveys.
- Docs are living drafts, not contracts.

## Workspace decisions

- 2026-07-19: Teaching files live in `docs/teach/`, committed to the repo.
- 2026-07-19: Glossary rewritten language-free after the disclosure above.

## Lesson arc (revised 2026-07-19 for the language-free path)

1. **Anatomy of one cell** ✅ — the atomic unit. *Has code citations; grandfathered
   in because it landed, but do not imitate its style.*
2. **The meter on the wire** ✅ — the proxy, why measurement sits outside the agent.
3. **Speed, honestly** — the two speeds, and spotting untrustworthy rows in his own file.
4. **Didn't deliver vs didn't run** — the fail/error split and why it changes rankings.
5. **Grading by consequence** — filesystem-not-transcript, and mutation grading.
6. **Reading the verdict** — running a sweep and interpreting the report end-to-end.
7. **Commissioning a task** — specifying a new task an agent will build, and
   reviewing what comes back. Replaces the old "extension seams" lesson.
8. **Patterns to steal** — what generalises to future benchmarking work.

**Removed from the arc:** "three extension seams" (adding a task / model / harness
by hand). Resolved 2026-07-19 — extension happens by directing an agent, so the
skill needed is *specification and review*, not authorship. See
`learning-records/0002`. **Do not offer a Python track again unless he raises it.**

## Grilling questions for later

- Can he defend *why* runs are sequential, unprompted?
- Can he distinguish current and historical timing using `docs/ladder-build.md`?
- Given a results row with a blank prefill speed, does he catch that the decode
  figure is blended and not comparable?
