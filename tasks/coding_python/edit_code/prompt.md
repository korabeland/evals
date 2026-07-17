# Task: Add a division function to an existing calculator module

You will find `calc.py` in your current working directory. It already
defines `add(a, b)`, `subtract(a, b)`, and `multiply(a, b)`. Edit this file
in place to add one new function:

```python
def divide(a, b):
    ...
```

## Behavior contract

- `divide(a, b)` returns `a / b` for any `b != 0`.
- When `b == 0`, `divide` raises `ValueError` (any clear message is fine).
  It must not let the built-in `ZeroDivisionError` propagate — catch it (or
  check `b == 0` up front) and raise `ValueError` instead.

## Acceptance criteria

- `calc.py` at the workspace root defines `divide(a, b)` with the exact
  signature and behavior above.
- `add`, `subtract`, and `multiply` still exist in `calc.py` with their
  original behavior, unchanged.

## Constraints

- **Change nothing else.** Do not modify, rename, remove, or "improve" the
  existing `add`, `subtract`, or `multiply` functions, their docstrings, or
  any other part of the file. Add only the new `divide` function.
- Do not create any additional file. Standard library only.
