# Classify bench

Run `python3 cli.py bench classify --model NAME --mode router` or use
`--mode judge`. Both modes call Ollama directly and append one row per item to
your results file under `task=classify-router` or `task=classify-judge`.

`/api/show` metadata determines whether a local model has the `decision`
capability. Decision models use `POST /v1/systemone` with typed questions;
chat models use `/api/chat` and a fixed JSON-label prompt with thinking disabled
so the 128-token answer budget remains available for the label. Their result
rows record `thinking=off`. The decision API shape and response fields follow
Ollama's documentation at
https://github.com/ollama/ollama/blob/v0.40.3/docs/capabilities/decision.mdx.
The bench does not load models during metadata discovery.

## Router labels

`classify_router_items.json` contains 40 distinct items: 11 historical task
prompts, one paraphrase per original, and 18 new prompts. New prompts inherit
labels from the closest original task by task requirements. Historical labels
are based on whether that exact registered model has a passing Pi run for the
source task. `35B`, `9B`, and `9B-MTP` use `qwen3.6-35b-a3b`, `qwen3.5-9b`,
and `qwen3.5-9b-mtp` rows respectively. The cloud destination has no historical
rows, so no item marks it as a historical pass.

The printed baselines are always 35B and a prompt-length rule: choose 9B for
prompts of at most 350 whitespace-separated words, otherwise choose 35B.
Wrong-pick wasted time is estimated from the historical mean duration of
failed runs for the selected destination's registered model and source task.
Per-row latency is the classifier call duration. Confidence is summarized
with a Brier score when the model supplies it. Refusals, invalid labels, and
truncation are recorded as row failure reasons.

## Judge cases

The judge first uses retained workspaces referenced in your results file. It takes
the answer key from each saved `grader_stdout.txt` verdict and excludes runs
without a pass/fail grader verdict, including timeouts, crashes, and
`no_tool_calls` overrides. It reports the count excluded. Judge input contains
the task artifacts, but omits grader and harness diagnostics, hidden-test
logs, and bytecode. A run with a verdict and no remaining artifacts stays in
the set with an explicit empty-output description. When no valid retained
workspaces are found, the bench uses the labeled fixtures in
`classify_judge_fixtures.json` and reports that source.

To retain passing workspaces during a coding run, add
`--keep-passing-workspaces` to `python3 cli.py run`. The workspace lifecycle
and retention behavior are described in the [ladder guide](../docs/ladder-build.md).

Inputs are trimmed when they exceed known model/context limits. Tev1 and Laya
use conservative 2,050 and 1,024 token byte budgets; other models use context
metadata or configured context length. Trimmed judge inputs are counted and
excluded from saved report accuracy. Refusals are counted, and System One's
HTTP 413 responses and recognized HTTP 400 token-limit rejections are reported
separately from outages.
