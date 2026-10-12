# Classify bench

Run `python3 cli.py bench classify --model NAME --mode router` or use
`--mode judge`. Both modes call Ollama directly and append one row per item to
`results.csv` under `task=classify-router` or `task=classify-judge`.

`/api/show` metadata determines whether a local model has the `decision`
capability. Decision models use `POST /v1/systemone` with typed questions;
chat models use `/api/chat` and a fixed JSON-label prompt. The decision API
shape and response fields follow Ollama's documentation at
https://github.com/ollama/ollama/blob/v0.40.3/docs/capabilities/decision.mdx.
The bench does not load models during metadata discovery.

## Router labels

`classify_router_items.json` contains the 11 task prompts and three reworded
variants for each, for 44 total items. Each variant inherits the nearest
original task's labels. A target is labeled as passing when at least one
historical Pi run for that task has `status=pass`. The 35B label uses
`qwen3.6-35b-a3b`; the 9B label uses `qwen3.5` 9B tags. `cloud` is an
available destination label, but this checkout's `results.csv` has no cloud
rows, so none of the checked-in items mark it as a historical pass.

The printed baselines are always 35B and a prompt-length rule: choose 9B for
prompts of at most 350 whitespace-separated words, otherwise choose 35B.
Wrong-pick wasted time is estimated from the historical mean duration of
failed runs for the selected model and original task. Per-row latency is the
classifier call duration. Confidence is summarized with a Brier score when
the model supplies it. Refusals, invalid labels, and truncation are recorded
as row failure reasons.

## Judge cases

The judge first uses existing retained workspaces referenced in results.csv.
Run coding tasks with `--keep-passing-workspaces` to preserve future passing
artifacts; this is off by default. Failures remain retained as before. When
no valid retained workspaces are found, the bench uses the small checked-in
fixture set in `classify_judge_fixtures.json`, whose pass/fail labels are
explicitly known. Judge accuracy therefore reports agreement with historical
grader outcomes for retained runs, or agreement with fixture labels when
using the fallback.

Decision-model inputs are trimmed when they exceed known model/context
limits. Tev1 and Laya use conservative 2,050 and 1,024 token byte budgets;
other models use context metadata or their configured context length.
