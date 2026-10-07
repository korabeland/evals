# 2026-10-07 — Long-time T1 pass review

**Run:** nightly `qwen3.6-35b-a3b` × Pi, `coding-python-ladder` v1, `--long-time-pass` (T1 only, 600s agent cap), 3 reps. Run id `20261007T020016554575-1a445b`, published in commit `2d0f5d4`.

**Result: 1/9.** room_schedule 1/3 · config_parser 0/3 (all timeout) · totals_cli 0/3 (all wrong_answer). Decode was healthy (68–78 tok/s), so the model and setup were fine.

## Conclusion: more agent time doesn't rescue T1

The pass tested whether the T1 failures at the standard 240s cap were just a cap that was too short. Mostly they weren't. config_parser failed at both caps, and totals_cli only changed from timing out to giving wrong answers.

**The tasks are the bottleneck, not the 35B.** Every model, harness and cap since 10-05:

| Task | Passes / runs |
|---|---|
| t1_config_parser | 0 / 39 |
| t1_totals_cli | 1 / 39 (ornith-1.5:9b, 600s pass) |
| t1_room_schedule | 11 / 39 |

That matches `docs/ladder-build.md`: "T1/T2 difficulty is not yet calibrated."

## How each task fails

These shapes are read from the logged token counts. The failed workspaces had not been inspected when this was written.

- **config_parser: overthinking.** Rep 2 generated 37,760 completion tokens on 40,709 prompt tokens, which is about 555 of its 600s spent decoding. That means a few huge reasoning turns, not a long edit/test loop. Timeout rows with blank token counts (rep 0, and all 3 reps on 10-06) most likely mean one response that never finished before the cap.
- **room_schedule rep 1: probably a hung tool call.** It timed out at 600s with only 3,296 completion tokens, about 45s of decode, leaving roughly 9 minutes unaccounted for. Other models show the same idle-timeout shape (e.g. 51 completion tokens in a 360s timeout). The suspected cause is a bash command that never returned, such as a stdin wait or an infinite loop. **Unconfirmed:** check the harness stdout in `evalrun-hda8kyie`. If confirmed, it's infrastructure being scored as a model failure, and the fix is a per-command timeout in the Pi adapter.
- **totals_cli: two grader traps.** These were found by reading the code; nothing was executed. Rep 2 churned through 645k prompt tokens.
  1. *Precision.* `1e200 + 1 − 1e200` must print `1.00`, but `Decimal`'s default 28-digit context gives `0.00`. The prompt's "exact decimal arithmetic" covers this, but it's a single trick. The reference solution (`tests/solutions/t1_totals_cli/totals.py`) sizes the precision itself.
  2. *Signed zero.* An account totalling −0.005 must print `-0.00`. The prompt never specifies this.

  To confirm, check `hidden_tests.log` in `evalrun-3v83zh27`, `evalrun-r5gzd722` and `evalrun-2zm8rlde`.

## Proposed next steps

1. **Stop re-running the long-time pass.** It has answered its question.
2. **Run a thinking-off A/B for the 35B** at standard caps. Add a new `models.toml` entry with the same tag and sampling and `thinking = "off"`, so thinking is the only variable that changes:

   ```toml
   ["qwen3.6-35b-a3b-nothink"]   # thinking-off arm for A/B against qwen3.6-35b-a3b
   tag = "qwen3.6-35b-a3b"
   backend = "local"
   temperature = 0.6
   sampling = { top_p = 0.95, top_k = 20, presence_penalty = 0.0 }
   context_length = 64000
   thinking = "off"
   ```

   `python3 cli.py run --model qwen3.6-35b-a3b-nothink --harness pi --pack coding-python-ladder --reps 3`
3. **Recalibrate T1 as `coding-python-ladder` v2.** State the precision and signed-zero rules in the totals_cli prompt, and consider splitting config_parser's dense spec into fewer rules per sentence. Reports never pool versions, so a version bump keeps the old rows valid. Being more precise matches the director-quality prompt rule.
