Build a dependency ordering tool as a small Python package `deporder/` with `graph.py`, `lockfile.py`, `cli.py`, and `__init__.py`. Read a JSON object mapping package names to arrays of dependency names. Expose `resolve(graph)` from `deporder.graph`; it returns a deterministic dependency-first list, with alphabetically sorted choices when multiple packages are available. A dependency missing from the object must raise `ValueError` with a useful message. Cycles must raise `ValueError` with a message that identifies a cycle.

Add `python -m deporder.cli INPUT.json OUTPUT.txt`. On success, exit with code 0 and write one package per line in the same order. On invalid JSON, missing dependencies, or cycles, exit nonzero, write a useful error to stderr, and leave an existing output unchanged. Use only the standard library and do not use the network.

Create your own checks, run the program, use its test output to find and fix failures, and stop only after your checks pass.
