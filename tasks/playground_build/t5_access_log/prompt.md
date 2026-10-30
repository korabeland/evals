Create a multi-file Python package in `accesslog/` with `parser.py`, `report.py`, `cli.py`, and `__init__.py`. Input is newline-delimited JSON. Each record has `method`, `path`, integer `status`, and nonnegative integer `duration_ms`. Ignore blank lines. Reject malformed records and invalid field types with a nonzero exit and useful stderr message.

Expose `summarize(lines)` from `accesslog.report`. Return a JSON-ready object with `requests`, `errors` (status >= 500), and `paths`, a mapping from path to `{count, errors, total_ms, average_ms}`. Average is rounded to two decimal places. `summarize` raises an exception for malformed records or invalid field types. The CLI is `python -m accesslog.cli INPUT OUTPUT.json`; on success it exits with code 0 and writes indented JSON atomically, sorted by path. Use only the standard library and do not use the network.

Create your own checks, run the program, use its test output to find and fix failures, and stop only after your checks pass.
