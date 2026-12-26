# Natural Plan Calendar Scheduling

This direct answer pack contains 100 fixed calendar prompts: 50 one-day weekday cases and 50 five-day work-week cases. It uses seed `20261220`; the Natural Plan repository revision is recorded in `source.json`. Prompts are in `data/cases.jsonl`; gold plans are in `data/answers.jsonl`, which the model request never reads.

Run the complete set with `python3 cli.py answer-pack --model <local-model-name> --pack natural-plan-calendar-scheduling`. To set how much the model thinks, add `--thinking <level>`; see [thinking level](../../docs/design.md#answer-pack-thinking-level). This sends one direct Ollama request per prompt, with temperature zero, and writes only to `results-natural-plan.csv`. A complete set is expected to take about 5–20 minutes on a local model. The build digest is recorded once at sweep start, so do not pull or refresh the model tag while a sweep runs.

The grader reads the first weekday and time proposal, then compares its exact minutes with the gold plan. It accepts hyphen or en dash separators and spacing on one line. A time suffix such as AM, PM, a.m. or p.m. makes the proposal fail. This exact-minute comparison is a local deviation from the pinned grader, which rounds minutes other than `30` down to the hour. It uses no judge and no network during grading. See `LICENSES.md` for attribution and licence terms.
