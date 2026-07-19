# Eval Suite Resources

The unusual thing about this mission: the highest-trust sources are **in this repo**.
The suite is the subject, so the code and its origin doc outrank any external write-up.

## Knowledge — primary (in-repo)

- [Requirements brainstorm — `docs/brainstorms/2026-07-16-local-model-eval-suite-requirements.md`](../brainstorms/2026-07-16-local-model-eval-suite-requirements.md)
  The origin doc. Every "why is it like this" answer traces here: F2 (daily-driver rule),
  Grading mechanism, Isolation & metrics, Cloud backends & cost. **Read this before any
  substantive session.** A living draft, not a contract.
- [Implementation plan — `docs/plans/2026-07-17-001-...-plan.md`](../plans/2026-07-17-001-feat-local-model-eval-suite-plan.md)
  Units U1–U10. Use for: what was built in what order, and which review findings were deferred.
- [`runner.py`](../../runner.py) — the module docstring (lines 1–21) is the single densest
  statement of the suite's design commitments. Use for: sequencing, containment, outcome taxonomy.
- [`proxy.py`](../../proxy.py) — docstring lines 1–22 state the framing invariant. Use for:
  how measurement stays harness-neutral.
- `git log` — commits are the change-rationale record; several encode live-verification findings.

## Knowledge — external

- [Lessons from the Trenches on Reproducible Evaluation of Language Models (arXiv 2405.14782)](https://arxiv.org/html/2405.14782)
  The EleutherAI team's write-up of what actually breaks LM evaluation in practice —
  prompt sensitivity, implementation drift, under-reported uncertainty. Use for: judging
  whether this suite's 5-task / low-rep design is defensible, and what to fix first.
- [EleutherAI `lm-evaluation-harness` (GitHub)](https://github.com/EleutherAI/lm-evaluation-harness)
  The reference implementation of the genre. Use for: contrast — it grades *text outputs*
  against answer keys, where this suite grades *the filesystem* after an agent acts.
  Reading its task-config format is the fastest way to see what this suite's `task.toml`
  chose to leave out, and why.
- [lm-eval-harness architecture walkthrough — Earl Potters](https://slyracoon23.github.io/blog/posts/2025-03-21_eleutherai-evaluation-methods.html)
  Plain-language tour of task modules / LM backends / orchestration. Use for: vocabulary
  when comparing architectures.

## Wisdom (Communities)

Not yet surfaced — deliberately deferred. This mission is codebase ownership first;
community input becomes useful at the "are my benchmark numbers defensible?" stage
(lesson 7-ish). Ask when you get there and I'll go find the high-signal ones.

## Gaps

- **Agentic-coding eval methodology specifically.** Most published eval-harness writing
  assumes single-turn text scoring. Multi-turn, tool-using, filesystem-mutating evals are
  thinner ground — worth a dedicated search before lesson 7.
- **Throughput measurement conventions.** No trusted source yet for how others define
  prefill vs decode tok/s at the proxy layer. This suite invented its own definition
  (`runner.py:236-247`); it needs an external sanity check.
