# Playground tasks with no recorded passes

Reviewed 2026-11-05 from the task prompts, hidden checks, graders, reference fixtures, and `playground-results.csv`.

## t2_csv_reconcile

**Verdict: prompt ambiguity, corrected.** The hidden checks require an unterminated quoted CSV field to fail. The prompt required rejecting malformed rows but did not specify malformed quoting, leaving the parser's permissive behavior ambiguous. The accepted reference fixture enables strict CSV parsing and passes the hidden checks. The prompt now explicitly requires rejecting malformed quoting, including unterminated quoted fields. The pack version is now 2 so new results are distinguishable. Its previous 48 failures (41 `wrong_answer`, 7 `timeout`) are not comparable to results under the corrected prompt. The `notes` column holds only temporary workspace paths, and those failing workspaces are no longer available, so it cannot identify the particular failed assertion.

## t6_tree_manifest

**Verdict: fair but hard.** The prompt states the hidden checks' tested behavior: recursive file hashing, symlink exclusion, sorted difference arrays, CLI exit behavior, and invalid path and metadata rejection. The reference fixture passes the hidden checks. The previous 48 failures (34 `wrong_answer`, 8 `timeout`, 6 `no_artifact`) do not point to a prompt or grader mismatch. The `notes` column holds only temporary workspace paths, and those failing workspaces are no longer available, so the failed assertions cannot be reconstructed. No prompt or test change is indicated.

No fresh transcripts were needed to identify the CSV prompt ambiguity or to compare the tree-manifest contract. No failing-workspace retention option was added.
