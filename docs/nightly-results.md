# Publish nightly results

Use `playground-results.csv` for Playground task packs. This keeps those
measurements separate from the original `results.csv` baselines. Pass the same
repository-relative path to each command:

```sh
python3 cli.py run --model MODEL --harness HARNESS --pack PACK --results playground-results.csv
python3 cli.py report --results playground-results.csv
python3 cli.py publish-results --results playground-results.csv
```

Without `--results`, commands continue to use `results.csv`.

Whoever submits the eval jobs each night also submits one final publish job
last. Firstmate routinely does this. The checked-in publish job runs
`cli.py publish-results` without options, so it commits new rows in the default
`results.csv` and pushes to `main`. For a separate results file, the publish
command must include the same `--results PATH` argument used by the eval job.
Do not chain publication after individual eval jobs.
Nightshift runs queued jobs one at a time in submission order. This changes
only the submitted job files, not Nightshift itself.

From `~/ai-workstation/nightshift`, after submitting that night's eval job
files, submit [the publish job](examples/nightly-publish-results.toml) directly:

```sh
python3 -m nightshift.submit ~/ai-workstation/evals/docs/examples/nightly-publish-results.toml
```

The [publish job](examples/nightly-publish-results.toml) owns the launchd
command, environment, and resource settings.

Individual Git commands time out after two minutes. Publication logs start with
`publish-results:`. A refused publication, a rejected push, a rebase failure,
and other Git or file errors return nonzero, so Nightshift records the job as
failed. Results stay in the live folder for a later run.
Only a successful publication and a skip with no new rows or pending commits
return zero.
For `results.csv`, the commit message is
`chore(results): nightly <UTC date> (<n> rows)`. A separate results file uses
`chore(results): publish <path> <UTC date> (<n> rows)`. The date is the
publication date and the count covers all previously uncommitted rows,
including rows left by earlier nights.

## Results from the night folder

Night jobs can run in a second copy of the suite, `lab-nights/evals` beside the
live folder. It cannot push. Each publish command collects the new rows of its
own results file from there and appends them to the live file.

The default command (no `--results`) also publishes every other
`*results*.csv` in the night folder, such as answer-pack results, under
`night-results/`. Trial and memory-check files (names containing `smoke` or
`memcheck`), `ratings.csv`, backups and subfolders are never collected.

A row counts as new when no committed results file holds the same content.
An unfinished last line waits for the next run. When the live folder is behind
`origin/main`, it takes that first, so appended rows do not conflict.

Every new row is checked before it is published. Home folder paths in night
rows are shortened to `~`, and the night file keeps the original. A night row
with an email address, a key or token, this account's or computer's name, or a
column outside the results schema is held back: the other rows publish and the
job fails, naming the file, record number and kind. A row written directly in
the live folder with any of these, a home path included, stops that file.

To update the night folder's code after it has appended rows, first confirm the
rows are on `origin/main`. Then restore the appended results files there with
`git restore <file>` and fast-forward. Do this only when no open test series
depends on its grader.

## Publication rules

Publication requires the live checkout to be on `main`, with nothing except
the selected results CSV staged. Historical rows and the header must remain
unchanged.
An unmet requirement refuses publication and returns nonzero, even when there
are no new rows. Pending local merge commits or commits that change other files
do the same. The log line starts with `publish-results: failed:` and names the
reason.
Unrelated unstaged and untracked files are preserved. The publisher uses a
private Git index and creates commits without hooks, so no other file or
co-author trailer is added. It does not stash, reset, discard changes, rewrite
remote history, or force push.

The publisher fetches `origin/main`. If there are pending local commits,
publication proceeds only when each commit changes the selected results CSV
alone.
When remote main has advanced, only those results commits are rebased in a
temporary clone inside the evals directory. A conflict aborts that temporary
rebase, leaving the live checkout exactly as it was before replay. Independent
appends to the same CSV can conflict; the publisher does not invent a merge.
A successful replay is installed only if Git can preserve local edits.
Overlapping dirty or untracked files cause a failure without overwriting them.

A push failure leaves the local results commit intact. The next publication
retries pending results commits even if no new rows were added. With no new
rows and no pending commit, the command logs a skip. If the final job never
runs, the next night's final job picks up the accumulated rows. A persistent
merge conflict needs operator resolution before a later run can publish.

HTTPS uses Git's configured credential helper, `gh auth git-credential`.
The following read and dry-run checks passed in a stripped launchd-like
environment on 2026-10-05, from the isolated task checkout. They did not push
to real main:

```sh
env -i HOME="$HOME" PATH=/usr/bin:/bin:/usr/sbin:/sbin /bin/zsh -lc 'export PATH="$HOME/.local/bin:$PATH"; git ls-remote origin refs/heads/main; git push --dry-run origin HEAD:refs/heads/main'
```

Real commit, replay, conflict-abort, and rejected-push behavior is tested
against disposable local bare repositories in `tests/test_publish_results.py`.
