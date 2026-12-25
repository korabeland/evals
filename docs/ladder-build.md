# Coding ladder build

The smoke pack is coding-python version 2. Historical version 1 rows remain unchanged and reports never pool the versions. Version 2 closes the calculator preservation, word-count edge-case, hard-coded CSV and password mutation gaps.

Coding-python-ladder version 2 contains three T1 tasks and three T2 tasks. Version 2 hardens the `t2_event_journal` and `t2_inventory_reservations` hidden tests. The tasks are original. T1 checks parser rules, room allocation and a CSV CLI. T2 checks persistent reservations, a compatible multi-file rename and two implementations of an event journal. The graders and their fixtures stay outside the agent workspace. Each task declares its agent cap; the standard pass currently gives both T1 and T2 a 600-second cap. Grader timeouts remain separate.

Run tests from the repository root:

    /opt/homebrew/Caskroom/miniforge/base/bin/python3 -m pytest tests/

For automated syntax and test checks, see the [Checks workflow](../.github/workflows/checks.yml). The memory-warning test runs only on macOS when `sysctl` is available.

Password-task grading verifies a pytest-equipped interpreter before running. It prefers miniforge and falls back to the suite interpreter. The harness receives that interpreter's directory on PATH for the password task. The [password grader](../tasks/coding_python/write_tests/grade.py) owns the mutation contract.

Install mini-swe-agent locally, after checking for existing copies:

    /opt/homebrew/Caskroom/miniforge/base/bin/python3 -m venv .venv-mini
    .venv-mini/bin/python -m pip install -r requirements-mini.txt

Run a short daily-driver screen on the three adapters:

    /opt/homebrew/Caskroom/miniforge/base/bin/python3 scripts/smoke_screen.py

The screen checks that the daily driver is already resident. It does not pull or load an absent model. It runs all five T0 tasks once per harness with a 90-second upper cap. Add --reps 3 for three repetitions. Measurements go to artifacts/smoke-results.csv, separate from historical results.

Pi uses checkout-local configuration, an explicit read/write/edit/bash tool list, medium harness thinking, and disabled context-file, skill, extension, prompt-template and session discovery by default. The controlled `--aid` exception is documented in the [aid guide](aids.md). When a model sets max_tokens, Pi's generated model entry carries that reply cap, and its condition records the cap with the pinned flags. Harness versions and applied model settings are recorded separately. OpenCode uses isolated configuration and JSON output. Qwen-Code starts every run in a new, empty home folder with automatic memory off. Mini-swe-agent uses its own text-based bash agent loop and saves its trajectory.

Local OpenAI and Anthropic task requests use a native Ollama bridge to apply resolved sampling and supported thinking values. Local sampling starts with installed model parameters from /api/show, including temperature, top_k, top_p and penalties. Registry overrides take precedence, and harness sampling overrides are removed. Each row records resolved sampling values in sampling_params. Unspecified parameters remain engine defaults, not invented numeric values. The [model registry](../models.toml) owns the screen tags, precise-coding presets, thinking requests and context limits. The bridge supports text and tool exchanges; unsupported content and nonautomatic Anthropic tool choice are rejected.

Boolean thinking capability without a level list accepts explicit on/off. For a mixed list of boolean values and thinking levels, `on` resolves to boolean `true`. Unsupported local thinking requests or unavailable required metadata stop the cell before the harness starts and produce an infrastructure error. GGUF receives the requested context limit per request. MLX ignores per-request num_ctx, so a requested limit must match its resident context or, when unavailable, its model-level num_ctx before execution. Unknown or conflicting context stops cells that request an MLX limit. When only model parameters are available, condition records context_enforcement=unconfirmed:model-parameter. That declares configuration, not proof of backend enforcement. It describes one run, so runs with and without it share a score. The scorecard page shows it on its own run. Rows retain the effective context; the ignored MLX request override remains listed in sampling_params.unsupported. Metadata checks do not load, unload or reload models. Unsupported route settings are not recorded as applied.

Cloud entries support their own upstream and environment key. OpenRouter defaults to https://openrouter.ai/api, requires :free tags and free_tier=true. NVIDIA Build supports free-eligible entries; its upstream and credential defaults are documented in the [model registry](../models.toml). Pi sends NVIDIA Build task requests through the same logging proxy as other routes. Ollama Cloud can use a configured remote upstream, such as https://ollama.com, with OLLAMA_API_KEY by default. Without upstream, Ollama Cloud uses the signed-in local daemon. Cloud routes require explicit free eligibility. No cloud entry is enabled for paid use. Missing required keys skip cleanly. T3/T4 tasks are refused on cloud routes. The registry fields and examples live in the [model registry](../models.toml).

### Reading temperature in results

Harness rows carry up to three temperature records.

- `sampling_params.requested.temperature` and `sampling_params.effective.temperature` are the plan: the registry value and the value the runner resolved.
- `sampling_params.sent_temperature` is what the generation requests carried when they left the proxy, including requests the upstream then rejected and cloud requests where the harness chose the value. It is absent when no generation request went out, `null` when a request omitted temperature, and a list when requests in one run differed. The `sent.temperature` field in a retained `settings.json` follows the same rules.
- The `temperature` column is filled only when a resolved value was applied to a request the proxy saw succeed. A blank does not mean nothing was sent.

Rows written before `sent_temperature` was added do not have it, so its absence there says nothing. In those rows a blank column beside a numeric plan cannot show on its own whether the value was delivered. Rows in `results-archive-v1.csv` record the configured temperature only: the runner neither passed it to the harness nor enforced it in the proxy, and the value actually sent cannot be recovered.

Direct speed and tool benches use the configured Ollama route and credentials. They reject providers that do not support the native Ollama API. Bench rows record the temperature sent in each request: speed requests omit temperature, while tool requests send 0.

For report scoring, see the [daily-driver decision rule](brainstorms/2026-07-16-local-model-eval-suite-requirements.md#key-flows). New coding rows measure the full harness duration; older rows retain their original timing meaning and condition.

Aggregation and error replacement distinguish resolved sampling values, execution settings, harness version, model digest, route and the effective timeout schedule. Applied settings remain separate records, so timeouts share a cell with successful attempts under the same resolved settings. For `max_tokens`, the proxy records observed applied limits separately from the configured limit in `sampling_params.applied_max_tokens` and retained `settings.json`; when requests use different limits, the record lists each distinct value. OpenCode's condition records its configured context and output limits. Close-call advice compares common settings across harnesses while leaving adapter flags and versions out of comparison identity. Only mini-swe-agent's cells split by its fail-fast option; other harnesses' cells are compared under both settings, and identical advice is printed once. Every scheduled task in the tier needs five scored attempts before the advice clears. Coding-python versions 1 and 2 use the known five-task pack when rows lack schedule metadata. Other packs require a recorded schedule. Outcome meanings and verdict precedence live in the [grading contract](brainstorms/2026-07-16-local-model-eval-suite-requirements.md#grading-mechanism).

Harness execution requires macOS and confines writes to approved locations. See [Isolation & metrics](brainstorms/2026-07-16-local-model-eval-suite-requirements.md#isolation--metrics) for the sandbox boundary, per-run temporary files, and denial records. Failed workspaces are retained by default. Passing workspaces are deleted unless `--keep-passing-workspaces` is set on `run`; retained paths are recorded in the row's notes. Retained workspaces include harness stdout/stderr, grader stdout/stderr, mutation or hidden-test logs, and requested/applied settings. Pi JSON-lines stdout drops repeated partial-message and partial-tool events; its final events and raw last 64 KB are retained. Mini-swe-agent also retains its initial prompt, request starts and ends, bounded partial responses, lifecycle events, and process-exit timing. On timeout, the runner captures the mini process stacks before termination when that diagnostic is available. Other harness output is unchanged. For the router and judge benchmarks that consume retained workspaces, see the [classify bench guide](../benches/classify.md).

The accepted staged plan ships T0 to T2 and defers T3/T4 as private, parameterised tasks. A Pi extension, model pulls and paid cloud calibration remain follow-up work. For nightly submission and publication, see the [nightly results guide](nightly-results.md). T1/T2 difficulty is not yet calibrated by model sweeps.

For a separate ability pass on all three T1 tasks:

    python3 cli.py run --model lfm2.5-8b --harness pi --pack coding-python-ladder --reps 3 --long-time-pass

Repeat --model for each screen model. This pass selects T1 only and defaults to a 600-second agent limit. Add --long-time-limit SECONDS to choose a different limit. The value must be a positive integer and requires --long-time-pass. It records pass=long-time-t1 and its timeout schedule separately from standard rows, so reports cannot pool the passes. --task may select one T1 task; T2 and other packs are refused. Grader limits do not change.

For example, give Ornith 1200 seconds per T1 task:

    python3 cli.py run --model ornith-1.5-9b --harness pi --pack coding-python-ladder --reps 3 --long-time-pass --long-time-limit 1200

Rows record the actual limits in sampling_params.agent_timeouts and condition, including the T1 and T2 caps. Reports keep different limits separate.

For a temporary T1/T2 deadline experiment, use `--t1-agent-timeout-s SECONDS` and `--t2-agent-timeout-s SECONDS`. These change only the runner's agent deadline; task files and grader limits remain unchanged. They require the ladder pack and may raise or lower the task's normal agent limit. With `--long-time-pass`, the T1 override takes precedence over `--long-time-limit`; T2 overrides are refused because that pass selects T1 only.

For mini-swe-agent, `--mini-request-timeout-s SECONDS` changes the per-request timeout, which defaults to 120 seconds. It is refused when another harness is selected. `--thinking on|off` applies through the model capability resolver for that invocation; unsupported settings are reported as cell errors. Result conditions and sampling metadata record the effective request timeout and each supplied override.

Mini's request timeout is a transport read-inactivity limit, while the task timeout is the runner's total agent deadline. Thinking output is buffered on the client-facing leg, so thinking does not reset the request timer. When a request times out, the runner cancels and fences that cell, records `fail/request_timeout`, and does not start a replacement request; later requests to the cell receive HTTP 409 stating that replacements are not accepted. A task deadline remains `fail/timeout`. The timeout event records the configured limit, but the setting is not a strict elapsed-time deadline from dispatch. The `mini-retry-policy=single-attempt-v1` marker in the condition and sampling metadata identifies results collected with this behavior while keeping the shared protocol unchanged. The shipped mini adapter disables library retries. Passing `--mini-failfast-after-cancel` (default off) ends a still-running mini-swe-agent attempt after its generation is fenced. A recorded request timeout and upstream errors keep their existing result priority; otherwise the outcome is `fail/fenced_cancellation`. The condition records `mini-failfast-after-cancel=1`, and `sampling_params.overrides` records `mini_failfast_after_cancel: true`. Other harnesses are unaffected.

Each report failure summary appears directly beneath its measurement row. That row identifies the pack, tier, condition, timeout schedule and sampling settings. For the distinction between no_tool_calls and artifact failures, see the [grading contract](brainstorms/2026-07-16-local-model-eval-suite-requirements.md#grading-mechanism).
