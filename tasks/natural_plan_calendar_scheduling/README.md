# Natural Plan Calendar Scheduling

This direct answer pack contains 100 fixed calendar prompts: 50 one-day weekday cases and 50 five-day work-week cases. It uses seed `20261220`; the Natural Plan repository revision is recorded in `source.json`. Prompts are in `data/cases.jsonl`; gold plans are in `data/answers.jsonl`, which the model request never reads.

Run the complete set with `python3 cli.py answer-pack --model <local-model-name> --pack natural-plan`. This sends one direct Ollama request per prompt, with temperature zero, and writes only to `results-natural-plan.csv`. A complete set is expected to take about 5–20 minutes on a local model.

The grader compares a weekday and time interval that matches its time pattern with the gold plan. It compares minutes exactly, a local deviation from the pinned grader, which rounds minutes other than `30` down to the hour. The parser has a known limitation: it can ignore an endpoint suffix such as `p.m.`, and it can skip an invalid first interval ending in `PM` and accept a later interval. It uses no judge and no network during grading. See `LICENSES.md` for attribution and licence terms.
