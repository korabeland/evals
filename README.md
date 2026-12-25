# Model and agent evaluation suite

This repository holds an active evaluation suite for comparing local and cloud models on coding tasks and software-building work. It helps answer a practical question: which model and agent setup can complete the work reliably, and where does it fail?

The suite also tests models directly, without an agent setup. Results stay available so that decisions can be checked against individual runs.

Live scorecard: [korabeland.github.io/evals](https://korabeland.github.io/evals/), refreshed automatically when published results change.

## Quickstart on a clean Mac

Follow these six steps to go from nothing to a first scored run on macOS. You need [Homebrew](https://brew.sh) and a copy of this repository, with Terminal open in its folder. Running agent tasks requires macOS because the write boundary uses macOS `sandbox-exec`.

1. **Install uv and Ollama.** Node.js comes with them because step 2 needs it.
   ```sh
   brew install uv node
   brew install --cask ollama
   open -a Ollama
   ```
   Wait until Ollama is running in the menu bar.

2. **Install Pi (the default agent setup).**
   ```sh
   npm install -g @earendil-works/pi-coding-agent
   ```

3. **Run the setup check.**
   ```sh
   uv run cli.py check
   ```
   This prints one line each for Python, Ollama, the model, the agent, the test tool, and the browser, with the exact command to fix any missing item. It does not install anything itself.

4. **Download one starter model (about 6.6 GB).**
   ```sh
   ollama pull ornith-1.5:9b
   ```

5. **Run one task.**
   ```sh
   uv run cli.py run --model ornith-1.5-9b --harness pi --pack coding-python --task create_file
   ```

6. **Open your scorecard.**
   ```sh
   uv run cli.py view
   ```
   This opens a page in your browser that shows your results first, with a switch to the published ones. The page is one file, `artifacts/scorecard.html`, and it works without a network.

Your runs are saved in `my-results.csv`, in this folder. Git ignores that file, so your results stay on your computer and apart from the published ones in `results.csv`.

To add models, use another results file, or point to custom program paths without editing this repository, create an optional `~/.config/evals/settings.toml` file. Leave out any line you do not need:

```toml
results_file = "~/Documents/evals-results.csv"

[programs]
pi = "/custom/path/to/pi"

[models."my-model"]
tag = "my-model:latest"
backend = "local"
```

## How a run works

Each task starts in a fresh temporary workspace. On macOS, a write boundary limits where the agent can save files. The system records model traffic and checks the files the agent produced, or opens a web build in an automated browser. It saves the outcome and measurements for later comparison.

```mermaid
flowchart LR
    A[Task set] --> B[Fresh isolated workspace]
    B --> C[Agent setup + model]
    C --> D[Traffic recorder]
    D --> E[Checker]
    E --> F[Saved result]
```

The same run flow is available as [an SVG diagram](docs/assets/run-flow.svg) for reuse.

## What the suite has helped decide

- The first comparison of models and agent setups put Qwen 3.6 35B with Pi ahead of the other local pairs. It passed 40 of 41 attempts, and the run records are in [`results-archive-v1.csv`](results-archive-v1.csv).
- A harder coding ladder was added after the first task pack stopped separating stronger combinations. The ladder adds tasks with greater difficulty, as described in the [ladder guide](docs/ladder-build.md).
- A later comparison on version 3 of the software-building tasks put the Qwen 3.8 27B DFlash2 build ahead of Qwen 3.6 35B. With Pi, DFlash2 at medium thinking passed 63 of 76 attempts (83%). Qwen 3.6 35B with thinking on passed 32 of 54 attempts (59%). The run records are in [`playground-results.csv`](playground-results.csv).
- The scorecard below is a separate sample of later software-building results.

## Sample scorecard

These rows summarize `playground-build` results in `playground-results.csv` from 2026-11-01 through 2026-11-14. Attempts count rows with a pass or fail outcome. Pass rate is passed attempts divided by those scored attempts, rounded to the nearest whole percent. Each row uses Pi. Counts were recomputed from the CSV on this branch.

| Model | Agent setup | Task group | Attempts | Pass rate |
| --- | --- | --- | ---: | ---: |
| `qwen3.8:27b-dflash2-nvfp4-64k` | Pi | Software building | 259 | 76% |
| `qwen3.8:27b-mlx-64k` | Pi | Software building | 180 | 78% |
| `qwen3.6-35b-a3b` | Pi | Software building | 255 | 53% |

The rows show observed results, not a controlled head-to-head experiment. The data spans different run dates and conditions. The same scorecard is saved separately at [docs/assets/sample-scorecard.md](docs/assets/sample-scorecard.md).

## Defects the suite exposed

- One agent setup did not apply a model's configured reply limit. The integration was changed to pass that limit through and record it with the run settings. See [the fix](https://github.com/korabeland/evals/commit/ff7c5f1b6a634f0a1f23c6e30d06a257c36efd3f).
- Agents attempted writes outside their task workspace. The suite added macOS write confinement, and result notes now retain denied paths. The [design document](docs/design.md#isolation-and-metrics) describes the boundary, and [CSV rows](playground-results.csv) include denied-write notes.
- A timed-out request could be retried after cancellation. The suite now records the timeout as a scored failure and refuses replacement requests for that run. See the [timeout behavior](docs/ladder-build.md#coding-ladder-build) and [fix history](https://github.com/korabeland/evals/commit/f03c5b001019dc315e31e1fddd8e61855d50317c).

## Using the suite

Choose a task group, model, and agent setup to start a run. Some cloud models also need credentials. The [model registry](models.toml) lists configured models, and the [task guides](docs/ladder-build.md) and [Playground guide](docs/playground-build.md) explain how the suite isolates work and checks results. The [design document](docs/design.md) gives the rules behind the suite and the reasons for them. The report compares saved runs by task group and date.

`python3 cli.py view` draws the same results as a scorecard page, with models down the side and agent setups across the top. Each score shows its pass rate, its number of runs, and the range the true rate is likely to be in. Press a score to see its tasks and single runs. The page shows one version of one task set at a time. When settings changed between runs, the newest settings make the score, and older ones are listed beside it. Errors are shown as errors and never count as failures.

- `--results PATH` shows only that file as your results.
- `--out PATH` writes the page somewhere else.
- `--no-open` writes the page without opening a browser.

### Publishing your own scorecard

If you fork or copy this repository, GitHub Pages can publish your committed results using the included [Pages workflow](.github/workflows/pages.yml).

1. In your repository on GitHub, open **Settings**, then **Pages**, and set **Source** to **GitHub Actions**.
2. Commit your results CSV file (any CSV whose filename includes `results`) to `main`, or run the **Pages** workflow manually from the **Actions** tab. Git ignores `my-results.csv` until you add it on purpose with `git add --force my-results.csv`.
3. Wait for the workflow to finish. It runs `python cli.py view --no-open --out site/index.html`, checks that no raw home folder path appears in the page, and publishes it at `https://<your-username>.github.io/<your-repo>/`.

## Running the tests

The tests need Python 3.13 (the version CI uses) and a headless Chromium browser. Install the test requirements, then the browser, then run the suite with four tests at a time:

```
python3 -m pip install pytest -r requirements-browser.txt -r requirements-answer-packs.txt -r requirements-test.txt
python3 -m playwright install chromium
python3 -m pytest tests/ -n 4 --dist worksteal
```

Four workers need about 1 GB of memory across all the test processes together. The peak measured on macOS was 1,015 MiB at 4 workers, with the browser tests included. Running with no `-n` option needs less memory and takes about 3.6 times as long on the same Mac (583 s against 163 s).

CI runs the same tests on six machines, each taking one share of them. To refresh the timings that split the tests after adding or changing tests, run `python3 -m pytest tests/ -n 4 --dist worksteal --store-durations --durations-path .test_durations` and commit the updated `.test_durations` file.

For controlled Pi runs with one aid enabled, see the [aid guide](docs/aids.md). The suite keeps task instructions, model connections, automatic checks, and result history in this repository.

## License

This repository is licensed under the [MIT License](LICENSE): anyone may use, copy, change, and share it, including for commercial work, if they keep the copyright and permission notice.

The bundled IFBench and Natural Plan calendar scheduling packs keep their own licenses and attribution notices; see [tasks/ifbench/LICENSES.md](tasks/ifbench/LICENSES.md), [answer_packs/vendor/ifbench/LICENSE](answer_packs/vendor/ifbench/LICENSE), and [tasks/natural_plan_calendar_scheduling/LICENSES.md](tasks/natural_plan_calendar_scheduling/LICENSES.md).
