# Coding ladder build

The smoke pack is coding-python version 2. Historical version 1 rows remain unchanged and reports never pool the versions. Version 2 closes the calculator preservation, word-count edge-case, hard-coded CSV and password mutation gaps.

Coding-python-ladder version 1 contains three T1 tasks and three T2 tasks. The tasks are original. T1 checks parser rules, room allocation and a CSV CLI. T2 checks persistent reservations, a compatible multi-file rename and two implementations of an event journal. The graders and their fixtures stay outside the agent workspace. The standard pass gives T1 a 240-second agent cap and T2 a 600-second cap. Each smoke task also declares its own cap. Grader timeouts remain separate.

Run tests from the repository root:

    /opt/homebrew/Caskroom/miniforge/base/bin/python3 -m pytest tests/

Password-task grading verifies a pytest-equipped interpreter before running. It prefers miniforge and falls back to the suite interpreter. The harness receives that interpreter's directory on PATH for the password task. The [password grader](../tasks/coding_python/write_tests/grade.py) owns the mutation contract.

Install mini-swe-agent locally, after checking for existing copies:

    /opt/homebrew/Caskroom/miniforge/base/bin/python3 -m venv .venv-mini
    .venv-mini/bin/python -m pip install -r requirements-mini.txt

Run a short daily-driver screen on the three adapters:

    /opt/homebrew/Caskroom/miniforge/base/bin/python3 scripts/smoke_screen.py

The screen checks that the daily driver is already resident. It does not pull or load an absent model. It runs all five T0 tasks once per harness with a 90-second upper cap. Add --reps 3 for three repetitions. Measurements go to artifacts/smoke-results.csv, separate from historical results.

Pi uses checkout-local configuration, an explicit read/write/edit/bash tool list, medium harness thinking, and disabled context-file, skill, extension, prompt-template and session discovery. Its condition records a hash of pinned flags. Harness versions and applied model settings are recorded separately. OpenCode uses isolated configuration and JSON output. Mini-swe-agent uses its own text-based bash agent loop and saves its trajectory.

Local OpenAI and Anthropic task requests use a native Ollama bridge to apply maker sampling and supported thinking values. Omitting temperature in the registry uses the installed model parameters from /api/show, including top_k, top_p and penalties. Harness sampling overrides are removed. Published settings absent from Ollama can be supplied through the registry sampling table. Ornith uses its [maker recommendation](https://huggingface.co/ornith-ai/Ornith-1.5-9B) for precise coding tasks. Each row records resolved sampling values in sampling_params. Unspecified parameters remain engine defaults, not invented numeric values. The bridge supports text and tool exchanges; unsupported content and nonautomatic Anthropic tool choice are rejected. The retry registry explicitly requests thinking on. Boolean-only models record on or off. Unsupported thinking requests are named in condition and remain unapplied. For the current MLX engine, two live probes showed that num_ctx does not limit the prompt: requested 256 processed 612 tokens; requested 4096 processed 5012. The runner sends the same requested 32768 limit to GGUF and MLX. MLX is still recorded as not applied, with the observed resident context or published engine default when available. A sent option does not prove the backend honored it. The limitation appears in condition and sampling_params.unsupported. No model is unloaded or reloaded to change the setting. Native context overrides remain available for GGUF engines. Unsupported route settings are not recorded as applied.

Cloud entries support their own upstream and environment key. OpenRouter defaults to https://openrouter.ai/api, requires :free tags and free_tier=true. Ollama Cloud can use a configured remote upstream, such as https://ollama.com, with OLLAMA_API_KEY by default. Without upstream, Ollama Cloud uses the signed-in local daemon. Both Ollama Cloud routes require explicit free eligibility. No cloud entry is enabled for paid use. Missing required keys skip cleanly. T3/T4 tasks are refused on cloud routes. The registry fields and examples live in models.toml.

Direct speed and tool benches use the configured Ollama route and credentials. They reject providers that do not support the native Ollama API.

For report scoring, see the [daily-driver decision rule](brainstorms/2026-07-16-local-model-eval-suite-requirements.md#key-flows). New coding rows measure the full harness duration; older rows retain their original timing meaning and condition.

Aggregation and error replacement distinguish resolved sampling values, execution settings, harness version, model digest, route and the effective timeout schedule. Applied settings remain separate records, so timeouts share a cell with successful attempts under the same resolved settings. OpenCode's condition records its configured context and output limits. Close-call advice compares common settings across harnesses while leaving adapter flags and versions out of comparison identity. Every scheduled task in the tier needs five scored attempts before the advice clears. Coding-python versions 1 and 2 use the known five-task pack when rows lack schedule metadata. Other packs require a recorded schedule. Infrastructure exits remain errors with their reason retained. Proven upstream outages before any accepted model response remain errors, including at the agent cap. Other explicit model termination and agent timeouts are scored failures.

Failed workspaces retain harness stdout/stderr, grader stdout/stderr, mutation or hidden-test logs, and requested/applied settings. Their location is in the row's notes.

The accepted staged plan ships T0 to T2 and defers T3/T4 as private, parameterised tasks. A Pi extension, model pulls and paid cloud calibration remain follow-up work. For nightly submission and publication, see the [nightly results guide](nightly-results.md). T1/T2 difficulty is not yet calibrated by model sweeps.

For a separate ability pass on all three T1 tasks:

    python3 cli.py run --model lfm2.5-8b --harness pi --pack coding-python-ladder --reps 3 --long-time-pass

Repeat --model for each screen model. This pass selects T1 only and sets the agent limit to 600 seconds. It records pass=long-time-t1 and its timeout schedule separately from standard rows, so reports cannot pool the passes. --task may select one T1 task; T2 and other packs are refused. Grader limits do not change.

For a completed Pi run missing its artifact, a valid transcript with no structured tool call produces failure_reason=no_tool_calls. Plain text containing JSON commands is not tool use. Actual tool calls with a missing file remain no_artifact; incorrect artifacts remain wrong_answer. Agent limits remain timeout even if no tools ran. Missing, malformed or incomplete transcripts keep the original failure reason. Reports show failure counts and continue reading historical rows without relabeling them.
