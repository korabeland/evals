# Publish nightly results

Whoever submits the eval jobs each night also submits one final publish job
last. Firstmate routinely does this. The final job runs `cli.py publish-results`
alone, automatically committing all new rows in `results.csv` and pushing to
`main` once it runs. Do not chain publication after individual eval jobs.
Nightshift runs queued jobs one at a time in submission order. This changes
only the submitted job files, not Nightshift itself.

From `~/ai-workstation/nightshift`, after submitting that night's eval job
files, submit [the publish job](examples/nightly-publish-results.toml) directly:

```sh
python3 -m nightshift.submit ~/ai-workstation/evals/docs/examples/nightly-publish-results.toml
```

The example uses the launchd environment verified in Nightshift's evals
manifest: a login shell, the live evals directory, no foreign `PYTHONPATH`,
`~/.local/bin` prepended to `PATH`, and the absolute Miniforge interpreter.
The exact command inside `/bin/zsh -lc` is:

```sh
cd $HOME/ai-workstation/evals && unset PYTHONPATH && export PATH="$HOME/.local/bin:$PATH" && exec /opt/homebrew/Caskroom/miniforge/base/bin/python3 cli.py publish-results
```

The job needs no model. Its cap is five minutes and 0.5 GB. Individual Git
commands time out after two minutes. Publication logs start with
`publish-results:`. Push rejection, rebase failure, and other Git or file
errors return nonzero, leaving results in the live folder for retry next night.
Successful publication and benign skips, such as no new rows, return zero.
The commit message is `chore(results): nightly <UTC date> (<n> rows)`;
the date is the publication date and the count covers all previously
uncommitted rows, including rows left by earlier nights.

Publication requires the live checkout to be on `main`, with nothing except
`results.csv` staged. Historical rows and the header must remain unchanged.
Unrelated unstaged and untracked files are preserved. The publisher uses a
private Git index and creates commits without hooks, so no other file or
co-author trailer is added. It does not stash, reset, discard changes, rewrite
remote history, or force push.

The publisher fetches `origin/main`. If there are pending local commits,
publication proceeds only when each commit changes `results.csv` alone.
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
