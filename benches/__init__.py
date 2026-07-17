"""Direct-call benchmarks (unit U9) — harness = "direct", no workspace.

speed_bench.py and tool_bench.py each expose a `run(entry, results_path, ...)`
function called by the `bench` CLI subcommand. Unlike coding-pack tasks, a
bench talks to the model API directly: there's no harness subprocess, no
temp-dir workspace, and no grading engine — the whole cell is one function
call, which is why benches are a separate CLI subcommand rather than a route
through runner.run's matrix loop.
"""
