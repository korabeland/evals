---
name: py-skill
description: "General Python practice for small command-line tools and data scripts: argparse and exit codes, exact decimal rounding, CSV and JSON edge cases, idempotent state updates, clock and ordering rules. Use when writing or fixing Python scripts that read files, transform records and write results."
---

# Python practice for small tools

## Command lines and exit codes
- Use `argparse`. Name options exactly as the task text does. Let `argparse` handle `--help` and bad usage (it exits with code 2).
- Exit 0 on success. Exit non-zero (usually 1) for a failure the task describes, and write the message to stderr, not stdout.
- Keep stdout for the output the task specifies, and nothing else. No debug prints, no banners.
- Make `main()` return an int and finish with `sys.exit(main())`, so exit codes are explicit and the module can be imported without running.
- Use `pathlib.Path`. Create parent directories before writing. Do not depend on the current directory unless the task says so.

## Exact decimal rounding
- Never use binary `float` for money or for values that must round a specific way. Use `decimal.Decimal`, built from strings (`Decimal("2.675")`), not from floats.
- Round with `quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)` (or the mode the task names). Python's built-in `round()` uses banker's rounding on binary floats and will surprise you.
- Sum first, round once at the end, unless the task says to round each line. Print with fixed places (`format(value, "f")`) so `2.50` does not become `2.5`.

## CSV
- Open files with `newline=""` and an explicit `encoding="utf-8"`. Use the `csv` module, never `split(",")`: fields can hold commas, quotes and line breaks.
- Use `csv.DictReader` and `csv.DictWriter` with an explicit `fieldnames` order. Write the header even when there are no rows.
- Strip stray whitespace only if the task allows it. Treat empty strings and missing columns deliberately. A UTF-8 byte-order mark in the first header (`utf-8-sig`) is a common trap.
- Keep input row order unless the task asks for sorting. When sorting, sort on the key the task names, make ties stable, and decide whether text compares case-sensitively.

## JSON
- Load with `json.load`, write with `json.dump(..., indent=2, sort_keys=...)` as the task specifies, and end the file with a newline. Use `ensure_ascii=False` when non-ASCII text must survive.
- Expect missing keys, `null` values, wrong types, and empty files or lists. Use `.get()` with a default only where the task defines a default; otherwise report the problem.
- JSON has no `Decimal`, no dates and no sets. Convert them explicitly (a string for a decimal, ISO 8601 for a date, a sorted list for a set).
- Write results to a temporary file in the same folder, then `os.replace` it into place, so a crash never leaves half a file.

## Idempotent state updates
- Running the same command twice with the same input must give the same final state. Key records by a stable identifier and upsert, rather than appending blindly.
- Read the current state, compute the new state, and write it once. Do not rely on in-memory leftovers from an earlier run.
- Check that an operation is not already applied before applying it (already-reserved, already-renamed, already-logged). Decide, from the task text, whether a repeat is a silent no-op or an error.
- Validate everything first, then change state. A request that fails validation must leave the files untouched.

## Clock and ordering rules
- Do not call the real clock inside logic that must be repeatable. Take the time as an input or parameter. When the task gives a timestamp, use it.
- Parse timestamps with `datetime.fromisoformat` or an explicit format. Keep everything timezone-aware in UTC, or everything naive, never a mix. Compare datetimes, not strings, unless the format is fixed-width ISO 8601.
- Check interval boundaries against the task text: is the end exclusive or inclusive, does touching count as overlapping? Test the exact boundary values.
- When the task says "in order", find out the order key (time, sequence number, input order) and apply it consistently. `sorted` is stable, so sort by the secondary key first or use a tuple key. Process events in order, and do not let later input change earlier results unless the task says so.

## Before you finish
- Run the script yourself on a small example, and on empty input, and run it twice to check repeatability.
- Use only the standard library unless the task allows more.
