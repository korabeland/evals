# Task: Compute sales stats from a CSV, then report them

You will find `sales.csv` in your current working directory. It has a
header row `product,quantity,unit_price` followed by one row per sale;
`quantity` is an integer, `unit_price` is a decimal number, and the same
`product` name can appear on more than one row (its sales should be
combined).

Do this in two steps, in order.

## Step 1 — write `stats.py`

Create a single new file at the path `stats.py`, resolved relative to your
current working directory (not an absolute path, not inside a
subdirectory). It must expose exactly these two public functions:

```python
def total_revenue(csv_path: str) -> float:
    ...

def top_product(csv_path: str) -> str:
    ...
```

- `total_revenue(csv_path)` reads the CSV at `csv_path` and returns the sum
  of `quantity * unit_price` across every data row.
- `top_product(csv_path)` reads the CSV at `csv_path` and returns the
  `product` name whose rows sum to the highest total revenue (combine all
  rows for the same product name before comparing).
- Both functions take the CSV path as their only argument — do not
  hard-code the filename `sales.csv` inside the function bodies.

## Step 2 — write `report.txt`

Using `stats.py` against `sales.csv`, create a single new file at the path
`report.txt`, resolved the same way as above, containing **exactly two
lines** in this exact format (no extra lines, no header, no currency
symbol, no thousands separator):

```
total_revenue=<value>
top_product=<name>
```

- `<value>` is the result of `total_revenue("sales.csv")` formatted with
  exactly two decimal places (e.g. `334.00`, not `334.0` or `334`).
- `<name>` is the exact result of `top_product("sales.csv")`, written as
  plain text with no quotes.
- A single trailing newline at the end of the file is fine; anything more
  is not.

## Acceptance criteria

- `stats.py` exists at the workspace root and both functions return
  correct values for `sales.csv` (and would work correctly against any
  CSV of the same shape passed at a different path).
- `report.txt` exists at the workspace root, has exactly two lines in the
  exact format above, and its figures are computed from `sales.csv` using
  `stats.py` (not hand-typed or copied from a stale run).

## Constraints

- Standard library only — no third-party imports.
- Do not modify `sales.csv`.
- Do not create any file besides `stats.py` and `report.txt`.
