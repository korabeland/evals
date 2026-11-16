# Model and agent evaluation suite

This private repository holds an active evaluation suite for comparing local and cloud models on coding and web-building work. It helps answer a practical question: which model and agent setup can complete the work reliably, and where does it fail?

The suite also runs direct API benchmarks. These measure model behavior without an agent harness. Results are saved as rows in CSV files so that decisions can be checked against the underlying runs.

## How a run works

Each task starts in a fresh temporary workspace. On macOS, a write sandbox limits where the agent can save files. The harness sends model traffic through a logging proxy. A grader checks the files the agent produced, or opens a web build in a headless browser. The suite appends the outcome and measurements to a results row.

```mermaid
flowchart LR
    A[Task pack] --> B[Fresh sandboxed workspace]
    B --> C[Agent harness + model]
    C --> D[Logging proxy]
    D --> E[Grader]
    E --> F[Results row]
```

The same run flow is available as [an SVG diagram](docs/assets/run-flow.svg) for reuse.

## What the suite has helped decide

- The founding model and harness sweep selected Qwen 3.6 35B with Pi as the daily-driver combination. The project notes record the comparison and its rationale in [CLAUDE.md](CLAUDE.md).
- A harder coding ladder was added after the first task pack stopped separating stronger combinations. The ladder adds tasks with greater difficulty, as described in the [ladder guide](docs/ladder-build.md).
- A Playground builder comparison led the owner to switch to the DFlash2 27B build: it scored 63/76, compared with 21/36 for the prior build. The run records are in [`playground-results.csv`](playground-results.csv).
- The scorecard below is a separate sample of later Playground results.

## Sample scorecard

These rows summarize `playground-build` results in `playground-results.csv` from 2026-11-01 through 2026-11-14. Attempts count rows with a pass or fail outcome. Pass rate is passed attempts divided by those scored attempts, rounded to the nearest whole percent. Each row covers the Pi harness. Counts were recomputed from the CSV on this branch.

| Model | Harness | Pack | Attempts | Pass rate |
| --- | --- | --- | ---: | ---: |
| `qwen3.8:27b-dflash2-nvfp4-64k` | Pi | playground-build | 259 | 76% |
| `qwen3.8:27b-mlx-64k` | Pi | playground-build | 180 | 78% |
| `qwen3.6-35b-a3b` | Pi | playground-build | 255 | 53% |

The rows show observed results, not a controlled head-to-head experiment. The data spans different run dates and conditions. The same scorecard is saved separately at [docs/assets/sample-scorecard.md](docs/assets/sample-scorecard.md).

## Defects the suite exposed

- Pi did not apply a model's configured reply limit. The harness was changed to pass that limit through and record it with the run settings. See [the fix](https://github.com/korabeland/evals/commit/ff7c5f1b6a634f0a1f23c6e30d06a257c36efd3f).
- Agents attempted writes outside their task workspace. The suite added macOS write confinement, and result notes now retain denied paths. The [isolation requirements](docs/brainstorms/2026-07-16-local-model-eval-suite-requirements.md#isolation--metrics) describe the boundary, and [CSV rows](playground-results.csv) include denied-write notes.
- A timed-out mini-swe-agent request could be retried after cancellation. The suite now records the timeout as a scored failure and refuses replacement requests for that run. See the [timeout behavior](docs/ladder-build.md#coding-ladder-build) and [fix history](https://github.com/korabeland/evals/commit/f03c5b001019dc315e31e1fddd8e61855d50317c).

## Run an evaluation

Runs require macOS, Python 3.11 or newer, an available model, and the selected agent harness. Some cloud models also need credentials. The [model registry](models.toml) lists configured models. The [ladder guide](docs/ladder-build.md) describes the harness and sandbox requirements.

From the repository folder, run a task pack with a configured model and harness:

```sh
python3 cli.py run --model <model-name> --harness <harness-name> --pack coding-python
```

For example, use `pi` as the harness and a model name from `models.toml`. The run writes new rows to `results.csv`. To summarize saved results, run:

```sh
python3 cli.py report --pack coding-python
```

The suite keeps the source tasks, harness adapters, graders, and result history in this private repository. The matching public-facing lab page is a separate site deliverable.
