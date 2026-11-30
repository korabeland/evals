# Run aids (`--aid`)

The Pi harness switches every aid off on purpose: no context files, no skills, no extensions, no prompt templates. `--aid <name>` is the one controlled way to switch a single aid back on, so we can measure what it is worth.

```
python3 cli.py run --model <name> --harness pi --pack coding-python --aid self-check
```

An aid has one primary file kept in this repo under `aids/<name>/`. For each run the runner copies that file into the run's workspace, lets Pi load only it, and deletes it again as soon as the agent stops, before grading. Optional companion files are staged for the agent and removed at the same time. Graders and workspace checks never see aid files, and aid files never count as model output.

The `page-check` aid also stages its companion `page_check.py` command in the task folder. Its digest covers both the skill and command, and the command is removed before grading.

- **Condition column.** Aided rows end with `aid=<name>;aid-digest=<first 12 hex of sha256 of the aid contents>`. Editing an aid changes the digest, so old and new versions never share a label, and aided rows can never be mixed up with clean baselines. A run without `--aid` is byte-for-byte what it was before, condition included.
- **Results file.** Aided rows always go to `aid-results.csv`, not `results.csv`. Using `--results PATH` with `--aid` is refused.
- **Pi only.** `--aid` is refused unless every selected harness is `pi`. An unknown name is refused with the list of valid names, before any row is written.
- **Isolation check.** For a context-file aid Pi must look for context files again, so the runner checks the workspace, its parent folders, and Pi's runtime folder for other recognized context files: `AGENTS.md`, `AGENTS.override.md`, and `CLAUDE.md`, including uppercase `.MD` variants. If one exists, the cell is logged as `status=error` (`aid_not_isolated`) rather than producing a quietly contaminated row. A skill aid is passed to Pi by explicit path, with skill discovery still off.
- **Authoring rule.** Aids are written from the task prompts and general practice only. Nobody writing or editing an aid reads the hidden tests, graders or expected outputs.

## The two aids

- `self-check` (`aids/self-check/AGENTS.md`, a Pi context file): restate the task's inputs and outputs, write a quick script of checks from the examples and edge cases in the task text, run it, fix what fails, and finish only when it passes.
- `py-skill` (`aids/py-skill/SKILL.md`, a Pi skill): general Python practice: argparse and exit codes, exact decimal rounding, CSV and JSON edge cases, idempotent state updates, clock and ordering rules.
- `page-check` (`aids/page-check/SKILL.md` and `page_check.py`, a Pi skill and companion command): run `python3 page_check.py` in the task folder to inspect canvas pixels, console errors, and blocked requests to outside hosts. It uses the installed Playwright Chromium browser and does not contain grader expectations.

To run two aided repetitions for each model across playground-build-v4:

```
python3 cli.py run --model qwen3.8-27b-dflash2-64k --model qwen3.6-35b-a3b --harness pi --pack playground-build-v4 --reps 2 --aid page-check
```

Adding an aid: create `aids/<name>/` holding exactly one of `AGENTS.md` or `SKILL.md` (a skill's front matter `name:` should match the folder name). Optional companion files are staged beside the task artifacts and included in the digest. Not covered: other harnesses (mini, OpenCode).
