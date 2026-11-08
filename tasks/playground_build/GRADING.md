# Hidden grader contract map

This document maps each behavioral assertion in a task's `hidden_tests.py` to the exact sentence in that task's `prompt.md` that authorizes it. The quoted text is copied from the corresponding prompt. Test inputs are valid examples unless the mapping identifies them as rejected input.

## T1: expense ledger

| Hidden assertion | Exact prompt sentence |
| --- | --- |
| Missing-file `list` and successful `add` commands return code 0. | “Support `python -m ledger.cli PATH add DATE CATEGORY AMOUNT NOTE`, `list`, and `summary`.” “Successful commands exit with code 0.” |
| Each listed entry has exactly the documented fields, appears in insertion order even though dates are out of order, and preserves the supplied date, category, amount, and note. | “Persist entries as a JSON list with `id`, `date`, `category`, `amount` (a decimal string), and `note`.” “`list` prints JSON entries in insertion order.” |
| IDs are unique without requiring a particular starting value. | “Assign each entry a unique ID in insertion order; the starting ID is not fixed.” |
| The food amounts are totaled, categories appear in sorted order despite travel being added first, and category totals use two fractional digits. | “`summary` prints JSON mapping each category to its total decimal amount, sorted by category and formatted with exactly two fractional digits.” |
| Invalid date, blank category, or amount cases return code 2, print stderr, and leave the ledger bytes unchanged. | “Invalid dates, amounts, or categories, including a blank category, must leave the data file unchanged and print a useful error to stderr with exit code 2.” |

## T2: CSV reconcile

| Hidden assertion | Exact prompt sentence |
| --- | --- |
| Fully quoted valid input succeeds. | “A successful run exits with code 0.” “Accept valid CSV quoting, including fields quoted in every column.” |
| Output has the specified header, normalized values, combined amounts, right-file name, email ordering despite unsorted encounter order, and two-digit amounts. | “Headers are `email,name,amount`.” “Trim whitespace, lowercase email, and normalize names by collapsing internal whitespace while preserving case.” “Merge rows by normalized email, sum amounts, and use the nonempty name from the right file when both files contain the same email.” “Write rows sorted by email with a header and amounts formatted to two decimal places.” |
| Excess fractional digits fail with stderr and do not change existing output. | “Parse amount as a nonnegative decimal with at most two fractional digits.” “Reject malformed rows, duplicate headers, blank email/name, and invalid amounts with a nonzero exit and a useful stderr message.” “Write atomically: on any error, leave an existing output file byte-for-byte unchanged.” |
| Unterminated quoted rows fail for either input file and do not change existing output. | “Accept valid CSV quoting, including fields quoted in every column.” “Reject malformed CSV quoting, including unterminated quoted fields.” “Reject malformed rows, duplicate headers, blank email/name, and invalid amounts with a nonzero exit and a useful stderr message.” “Write atomically: on any error, leave an existing output file byte-for-byte unchanged.” |

## T3: dependency order

| Hidden assertion | Exact prompt sentence |
| --- | --- |
| `resolve` returns dependency-first orders and chooses alphabetically among currently available packages, including newly available packages. | “Expose `resolve(graph)` from `deporder.graph`; it returns a deterministic dependency-first list, with alphabetically sorted choices when multiple packages are available.” |
| Missing dependencies and cycles raise `ValueError` with a nonempty message. | “A dependency missing from the object must raise `ValueError` with a useful message.” “Cycles must raise `ValueError` with a message that identifies a cycle.” |
| Successful CLI calls return code 0 and write one package per line in resolver order. | “On success, exit with code 0 and write one package per line in the same order.” |
| Invalid JSON, missing dependencies, and cycles fail with stderr and preserve existing output. | “On invalid JSON, missing dependencies, or cycles, exit nonzero, write a useful error to stderr, and leave an existing output unchanged.” |

## T4: work queue

| Hidden assertion | Exact prompt sentence |
| --- | --- |
| Valid add and transition commands succeed; persisted records use the expected fields and statuses. | “Successful commands exit with code 0.” “Each item has `id`, `title`, and status `todo`, `doing`, or `done`.” “New items start as `todo`.” |
| Start, finish, and reopen enforce each allowed transition and persist the resulting state. | “Only todo items can start, only doing items can finish, and only done items can reopen.” “State must survive separate invocations.” |
| `list` returns all sorted records; `ready` returns only sorted todo records. | “`list` and `ready` each print a JSON array of objects with `id`, `title`, and `status`, sorted by ID; `ready` includes only todo items.” |
| Duplicate IDs, unknown IDs for all three transition commands, blank titles, and invalid transitions fail without changing the database and report stderr. | “Duplicate IDs, unknown IDs, blank titles, and invalid transitions must fail without changing the JSON database.” “Errors go to stderr with a nonzero exit code.” |

## T5: access log

| Hidden assertion | Exact prompt sentence |
| --- | --- |
| Blank lines are ignored, records counted, status 500 and 503 counted as errors, per-path counts and totals accumulated, and averages rounded to two places. | “Ignore blank lines.” “Return a JSON-ready object with `requests`, `errors` (status >= 500), and `paths`, a mapping from path to `{count, errors, total_ms, average_ms}`.” “Average is rounded to two decimal places.” |
| Malformed JSON, wrong field types, negative durations, and missing fields are rejected by `summarize`; the test accepts any raised exception type. | “Each record has `method`, `path`, integer `status`, and nonnegative integer `duration_ms`.” “`summarize` raises an exception for malformed records or invalid field types.” |
| A valid CLI run returns code 0 and writes the same summary with paths sorted despite unsorted input. | “The CLI is `python -m accesslog.cli INPUT OUTPUT.json`; on success it exits with code 0 and writes indented JSON atomically, sorted by path.” |
| Invalid input makes the CLI fail with stderr and preserves existing output. | “Reject malformed records and invalid field types with a nonzero exit and useful stderr message.” “The CLI is `python -m accesslog.cli INPUT OUTPUT.json`; on success it exits with code 0 and writes indented JSON atomically, sorted by path.” |

## T6: tree manifest

| Hidden assertion | Exact prompt sentence |
| --- | --- |
| `build` contains only the two regular files, their byte sizes, and their full SHA-256 digests; a symlink is omitted when the platform permits creating one. | “Expose `build(root)` to return a plain dict mapping each relative POSIX file path to a plain dict with keys `size` (integer byte count) and `sha256` (full lowercase 64-character SHA-256 hex digest).” “Ignore directories and never follow symlinks.” |
| `verify` returns empty lists for a matching tree and sorted missing, changed, and extra paths after unsorted edits create multiple entries in every list. | “Expose `verify(root, manifest)` to return a plain dict with keys `missing`, `changed`, and `extra`, each containing a sorted list of strings.” |
| `create` returns code 0 and writes the documented manifest mapping; `check` returns 0 for a match. | “Create exits 0 and writes a JSON object with file paths as keys and the `size` and `sha256` fields described above as values.” “Check exits 0 only when the tree matches; otherwise it exits 1 and prints a JSON object with sorted string arrays named `missing`, `changed`, and `extra`.” |
| A mismatched tree returns code 1 and prints the exact mismatch arrays. | “Check exits 0 only when the tree matches; otherwise it exits 1 and prints a JSON object with sorted string arrays named `missing`, `changed`, and `extra`.” |
| A non-object manifest, traversal path, boolean size, or incomplete digest returns code 2. No stderr output is required by this assertion. | “Manifest paths must be normalized relative POSIX paths without empty, `.` or `..` components.” “Invalid manifest input exits 2.” “Expose `build(root)` to return a plain dict mapping each relative POSIX file path to a plain dict with keys `size` (integer byte count) and `sha256` (full lowercase 64-character SHA-256 hex digest).” |
