lfm-no-tools.jsonl contains the session and final assistant message from the preserved 2026-10-04 LFM run at /var/folders/rx/ccvqvvc1239_17nnckxnq4vr0000gn/T/evalrun-jos7ptyj. The terminal agent_end marker is retained without its duplicate messages. User prompts and token delta events are omitted. The assistant response is plain text containing terminal commands, with no tool calls.
The `web_build/` pages are controlled browser-grader fixtures. See
`tests/test_web_build_grader.py` for their expected outcomes and the grader
behaviors they cover.
The `scorecard/` files are copies of published results rows, with their real
settings and times. `tests/test_viewer.py` reads them as a person's own results,
published results and self-check runs.
