# Model and agent evaluation suite

A command-line suite that benchmarks local (Ollama) and cloud models on coding-agent tasks, run headless through several agent setups ("harnesses"). [README.md](README.md) says what it is for and how to start. [docs/design.md](docs/design.md) holds the rules behind it and the reasons for them: read it before you change how runs, grading, results or comparisons work, and update it in the same change when a rule changes.

**This computer's own rules.** If the file `~/.config/evals/CLAUDE.md` exists, read it before you start any work here. It holds the rules for this computer, and they add to the ones below. If it does not exist, this computer has no extra rules.

## Rules the design depends on

- **Task packs are harness-neutral.** Prompt wording that only one harness needs lives in that harness's adapter, never in a task pack. Otherwise a comparison between harnesses measures the wording.
- **Task prompts are precise on purpose.** They are written the way a stronger model would brief a smaller one, with exact file paths and acceptance rules. Never simplify them into casual requests.
- **Results files are append-only.** Never rewrite, migrate or delete saved rows. The one tool that corrects a row is `cli.py recheck`, for rows the grader itself got wrong.
- **Plain over framework.** One person must be able to read the whole suite end to end. Prefer fewer, plainer parts.
- **Harness isolation protects the results.** The Claude Code adapter removes `ANTHROPIC_API_KEY` from the environment, because a stray key would benchmark a hosted model and save the row as a local one. It also gives Claude Code its own `CLAUDE_CONFIG_DIR`, because the user's own instructions and tools would add thousands of tokens the other harnesses never get.

## Conventions

- **Python**: 3.11 or newer (`tomllib`); CI uses 3.13. The runner needs only the standard library. Password-task grading needs pytest, and mini-swe-agent uses `requirements-mini.txt`.
- **Tests**: `python3 -m pytest tests/` from the repository root, or `-n 4 --dist worksteal` for four at a time. For one file: `python3 -m pytest -q tests/test_config.py`. [README.md](README.md#running-the-tests) lists what to install first. Tests never read your settings file and never call a model service.
- **Run an eval**: `python3 cli.py run --model <name> --harness <harness> --pack coding-python [--task <id>] [--reps N]`. Model names come from `models.toml` and from `~/.config/evals/settings.toml`; a name in both uses the settings file.
- **Benches**: `python3 cli.py bench speed --model <name>`, `bench tool --model <name>` or `bench classify --model <name> --mode router|judge`.
- **Report**: `python3 cli.py report [--pack ID] [--since DATE] [--until DATE] [--format table|json]`.
- **Scorecard page**: `python3 cli.py view [--results PATH] [--out PATH] [--no-open]` writes `artifacts/scorecard.html` and opens it. Runs committed to the repository are the published results; every other saved run is the person's own, and the two are never added together. Which runs share a score is decided in one place, `report.group_by_setup`, for the page and the report.
- **Results files**: runs save to `my-results.csv`, which Git ignores, unless `results_file` in the settings file or `--results` names another file. Runs with an aid save beside it with `aid-` in front of the name ([aid guide](docs/aids.md)). `results.csv` and the other committed CSV files are the published results, and `results-archive-v1.csv` is frozen.
- **Layout**: flat modules at the root (`cli.py`, `runner.py`, `proxy.py`, `grading.py`, `resultslog.py`, `report.py`, `viewer.py` with `viewer.html`, `config.py`, `settings.py`, `jobnames.py`, `ollamaapi.py`, `workspace.py`, `publish_results.py`, `night_results.py`), plus `harnesses/` (adapters), `tasks/<pack>/<task>/` (`task.toml`, `prompt.md` and `grade.py`), `benches/` and `tests/`.
- **Harnesses**: pi, qwen-code, goose, claude-code, opencode and mini-swe-agent. [docs/ladder-build.md](docs/ladder-build.md) covers how each one is started and isolated.
- **Aids**: the files under `aids/`, `AGENTS.md` and `SKILL.md` files included, are test material given to the models being tested. They are not instructions for work on this repository.
- **Adding a model**: one table in `models.toml` when anyone can download it, or in your settings file when it exists only on your computer. Quote keys that contain dots.
- **Adding a harness**: an adapter module in `harnesses/` and one entry in `config.HARNESSES`.
- **Job names**: a new pack or bench sends no job name until Switchboard's registry holds one and `jobnames.py` copies it.
- **Adding a task**: a new self-contained folder under its pack. Never name a harness inside `tasks/`. Write tasks and graders from scratch: the project that inspired their structure, rasbt/local-coding-agent-evals, has no license, so nothing may be copied from it.

## Test series

- Before a series of runs, write down the decision it settles, the evidence that settles it and the point where it stops.
- Test an added skill or tool as a separate condition, never mixed into a baseline.
- A new grade goes into a report, never over an old results row. The one exception is `cli.py recheck`, for rows the grader itself got wrong.
- Sequence cloud runs from the cheapest to the most expensive. A shared quota that runs out starves whatever runs last.
