# Task: Write tests that pin down a password validator's behavior

You will find `is_valid.py` in your current working directory. Read it
carefully — its module docstring states the exact validation rules that
`is_valid_password(password: str) -> bool` must implement.

Create a single new file at the path `test_is_valid.py`, resolved relative
to your current working directory (do not use an absolute path, and do not
create it inside any subdirectory).

## Contract

- `test_is_valid.py` must import `is_valid_password` from `is_valid` (e.g.
  `from is_valid import is_valid_password`) and define one or more plain
  test functions named `test_*`, each taking no arguments and using bare
  `assert` statements. No `pytest` import is required — plain `assert` is
  enough, since the file will be collected and run with `pytest`.
- The tests must thoroughly cover the **required behavior** described in
  `is_valid.py`'s docstring: every rule that makes a password valid or
  invalid must be exercised by at least one test case that would fail if
  that specific rule were silently removed from the implementation. A test
  suite that only checks trivially-true properties, or that never actually
  distinguishes a valid password from an invalid one on each rule, does not
  satisfy this contract.
- Running `pytest test_is_valid.py` in the workspace must exit successfully
  (all tests pass) against the provided, correct `is_valid.py`.

## Acceptance criteria

- `test_is_valid.py` exists at the exact path above, is importable by
  `pytest`, and all of its tests pass when run against the provided
  `is_valid.py`.
- The test suite is thorough enough that it would fail if any single one of
  the three validation rules stated in `is_valid.py`'s docstring were
  broken in the implementation.

## Constraints

- Standard library only, plus `pytest`'s bare-`assert` collection — no
  other third-party imports.
- Do not modify `is_valid.py`.
- Do not create any file besides `test_is_valid.py`.
