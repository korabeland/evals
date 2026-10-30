Build a persistent command line work queue as the four modules `workqueue/model.py`, `workqueue/store.py`, `workqueue/service.py`, and `workqueue/cli.py`. Commands use `python -m workqueue.cli DB`: `add ID TITLE`, `start ID`, `finish ID`, `reopen ID`, `list`, and `ready`.

Each item has `id`, `title`, and status `todo`, `doing`, or `done`. New items start as `todo`. Successful commands exit with code 0. Only todo items can start, only doing items can finish, and only done items can reopen. Duplicate IDs, unknown IDs, blank titles, and invalid transitions must fail without changing the JSON database. `list` and `ready` each print a JSON array of objects with `id`, `title`, and `status`, sorted by ID; `ready` includes only todo items. Errors go to stderr with a nonzero exit code. State must survive separate invocations. Use the standard library only, no network.

Create your own checks, run the program, use its test output to find and fix failures, and stop only after your checks pass.
