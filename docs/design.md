# Design

What the suite promises, and why it is built this way. The [ladder guide](ladder-build.md) covers current adapters, settings and task tiers.

## Shape

- **Three independent choices.** A run is a model, an agent setup (the "harness") and a task pack. Any part of that grid can run: one model on one harness on one task is as valid as a full sweep.
- **Task packs are harness-neutral.** A pack holds its task wording and its grader. Wording that only one harness needs lives in that harness's adapter. Otherwise a comparison between harnesses would measure the wording.
- **One failure never stops a sweep.** A failed or broken cell gets its own row with a reason, and the next one starts.
- **Repetitions are separate rows.** One pass or fail says little about a cell, so `--reps N` records each attempt and the report counts them.
- **Small enough to read end to end.** Plain Python modules, no framework, no web server, no accounts. `cli.py view` writes one local page. Models are never discovered or downloaded for you.

Tasks and graders are original. Their structure was inspired by [rasbt/local-coding-agent-evals](https://github.com/rasbt/local-coding-agent-evals), which has no license, so nothing is copied from it.

## Task wording

Prompts are written the way a stronger model would brief a smaller one: exact file paths, exact interfaces and stated acceptance rules. That keeps a pass or fail about doing the work, not about guessing what a vague request meant.

- Do not simplify a prompt into a casual request. It would test a different skill and break comparison with earlier rows.
- Doing more than asked is a failure the tasks look for, such as changing code the prompt did not mention.
- No other model writes, reviews or retries prompts during a run. That would add randomness and cost, and would measure the helper too.

The five smoke tasks each test one skill: create a file, write a function, edit code safely, write tests, and follow several steps. Add a task when two strong combinations tie, or when real use shows a gap.

## Comparison rule

The choice is always a pair: a model with a harness. Rank single cells, and never average a model across harnesses.

- Sort by pass rate, then by fewer seconds per passing run.
- Pass rate comes with a 95% Wilson interval, the range the true rate is likely to be in.
- Seconds per passing run is the total time of all scored attempts divided by the passes, so a failure costs its full time. A cell with no passes has no value.
- Tokens per second is shown to explain a result. It does not rank one.
- Never pool two versions of a task pack.
- Cloud cells are reference points beside the local ones. The close-call check looks only at local cells: when the top two are within 20 percentage points, run both at five repetitions before you decide.

The [ladder guide](ladder-build.md#coding-ladder-build) defines which settings must match for rows to share a cell.

## Results log format

- **Append-only CSV files, one per stream.** You can open a file and check what the runner did. Pass rates are worked out in code each time, never stored.
- **Never edit a row to change a real outcome.** A row that a configuration mistake or a bug made wrong may be corrected.
- **One wide, fixed set of columns.** A value that does not apply stays blank. A new measurement adds a column, and older rows read as blank there. [resultslog.py](../resultslog.py) owns the columns and their types.
- **Each row records what cannot be rebuilt later:** the model's content digest, the harness and pack versions, and the commit of the suite that ran it.
- `temperature` holds only a value that was applied. Less common sampling settings go in `sampling_params`.
- **Your rows stay apart from the published ones.** Runs save to `my-results.csv`, which Git ignores, unless your settings file or `--results` names another file. Runs with an aid save beside it, in a file whose name starts with `aid-`.

## Answer pack replies

Each answer pack row keeps the model's reply in `notes`, as JSON under `response` (IFBench grades sit beside it), so a surprising score can be read without running the model again. A request that got no reply leaves `notes` blank. Publishing a results file publishes its replies, and the publish check holds back a row whose reply looks like it holds private content.

## Answer pack thinking level

The answer packs (`cli.py answer-pack`) call Ollama directly. A run's thinking level is `--thinking <level>` when given, otherwise the model entry's `thinking`. The level is resolved against what the model lists, by the same rule as agent runs, before any prompt is sent, and an unsupported one stops the run. So on a model that only turns thinking on or off, `low`, `medium` and `high` all mean on. Each row records the value that was sent. With neither set, no level is sent, the row's `thinking` stays blank and the model runs at its own default. Models' defaults differ, so compare packs across models with the level set.

## Grading mechanism

A grader looks at the files in the workspace, never at what the model said it did. An agent that claims success but writes to the wrong folder fails.

- **Run the code.** The grader runs what the agent built and checks its behavior against hand-written expected values. A reference solution is used only where expected values are too awkward to write by hand.
- **Python standard library only** for the coding packs, so grading needs no install step and does not drift. This leaves a known gap: these packs do not test knowledge of outside libraries.
- **Exact paths.** Each prompt names the file to produce. If nothing usable is there, the reason is `no_artifact`.

| Status | Meaning | Reasons |
| --- | --- | --- |
| `pass` | The checks passed | |
| `fail` | The model did not deliver | `wrong_answer`, `no_artifact`, `no_tool_calls`, `timeout`, `crash`, and the more specific ones in the [ladder guide](ladder-build.md) |
| `error` | The suite or its services broke, so the row is not a measurement and should be run again | The recorded cause |

Browser checks have their own time limit, set for a machine running at background priority, where a good page takes several times as long as in a terminal. A shorter limit scores slow grading as a model failure.

`no_tool_calls` means a finished Pi run whose transcript holds no structured tool call, even if the right file exists. Text that only looks like a command is not tool use. Missing or incomplete transcripts keep the original verdict, and other harnesses do not use this reason.

A model service that failed before it accepted any reply is an error, even when the time limit was reached. Any other timeout or early stop is a scored failure, because leaving it out would flatter a model that hangs.

## Isolation and metrics

**Workspace.** Each run starts in a new temporary folder with its own `tmp` folder and the input files its task names. A passing workspace is deleted. A failed one is kept, and its path goes in the row's notes.

**Writes.** On macOS the harness runs under `sandbox-exec`. It may write only to its workspace, the state folders it needs, and `/dev/null`. Refused writes are kept in the logs and in the row's notes, even when the run passes. Reading and network access stay open.

**No personal setup.** A harness must not load the instructions, skills or memories of whoever runs it.

- Claude Code gets its own configuration folder and never sees `ANTHROPIC_API_KEY`. Its `CLAUDE_CODE_TMPDIR` points at the run's `tmp` folder.
- Qwen-Code gets an empty home folder, with automatic memory and the interactive shell off. Those rows carry `qwen-code-settings` in `condition`.

**One run at a time.** Two models sharing a GPU would slow each other down, so runs are never parallel.

**Measurements.** Every harness talks to the model through one logging proxy, which counts tokens and time in the same way for all of them. A harness that reports usage under names the proxy does not know still runs, but its row has no token counts.

- `decode_tokens_per_sec` is measured at the proxy, end to end, in the same way for every harness.
- `ollama_tokens_per_sec` is Ollama's own measurement. It is blank when a reply does not include it, and it is never mixed with the first number.

**Job names.** Switchboard, a small program that can sit in front of Ollama, records who sends each request. Every request the suite sends to Ollama on this computer carries an `X-Switchboard-Caller` header with the name registered for its pack or bench, so nobody has to guess whose work loaded a model. The names are copied from Switchboard's registry into `jobnames.py`. They are never built from a pack id, because a built name that the registry lacks counts as unknown. A pack without a registered name sends none and still runs. When `SWITCHBOARD_CALLER` is set, as Nightshift does for a night job with its own name, it wins. A hosted service never gets the header.

**Night folder.** Night jobs can run in a second copy of the suite, `lab-nights/evals` beside the live one, which cannot push. `publish-results` collects its new rows into the matching published file. Night runs save to their own file, `--results night-results.csv`, which Git does not track, so the copy can still take a plain fast-forward after its rows are published. Rows for `playground-results.csv` or `playground-v5-results.csv` go to `playground-night-results.csv` or `playground-v5-night-results.csv`, and an aided run with `--results night-results.csv` saves to `aid-night-results.csv` by itself. Publish each of those with `--results` naming the published file.

## Cloud backends and cost

Each model names its own backend, local or cloud. Cloud memory is not measured, and cloud speed includes the network.

A blank cost means no verified price was recorded. It does not mean the run was free, and the suite never estimates a price. The [ladder guide](ladder-build.md) lists the allowed cloud routes and their keys.
