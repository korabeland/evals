# playground-build

`playground-build` version 3 measures whether an agent can build and verify a small multi-file Python tool from a short brief. It contains six independent tasks. Each grader runs hidden behavioral checks after the agent stops.

`playground-build-v4` is a separate nine-task pack for local, interactive 3D web pages inspired by Pascal's Playground rungs 1 to 3. Its browser graders reuse the `web-build` checks for visible canvas content, mouse input, animation, page errors, and remote requests. The v4 animation check is looser than web-build's: after a 240 ms wait, at least 1% of the drawn pixels must change (web-build requires 5%), because the v4 prompts allow a small animated region such as a glow or a boat. A page that does not change at all, or changes by less than 1%, still fails with `animation_not_observed`. The reference scenes and deliberately broken scene are in `tests/fixtures/playground_build_v4/`.

Run and report v4 separately from the existing v3 measurements by using the Playground results file:

```sh
python3 cli.py run --model MODEL --harness HARNESS --pack playground-build-v4 --results playground-results.csv
python3 cli.py report --results playground-results.csv
```

## Page check limit, duration, and re-check

The v4 page check gets 120 s (the web-build and v3 packs keep their own limits). Each v4 task's outer grading limit (`timeout_s` in task.toml) is 150 s so it never cuts the check short. The 300 s agent build limit is unchanged. On the night of 2026-11-20 the old 40 s limit produced 41 `grader_timeout` rows out of 54, while the same pages checked by day took 12 to 18 s. The cause of the slow night checks is unknown.

Every graded run records how long its check took, as `grade_duration_s` (seconds) inside the `sampling_params` JSON cell. No CSV column was added, and older rows load unchanged.

To correct rows that failed with `grader_timeout`, re-run the current grader on their kept workspaces:

```sh
python3 cli.py recheck --pack playground-build-v4 --results playground-results.csv --dry-run
python3 cli.py recheck --pack playground-build-v4 --results playground-results.csv
```

`--reason` picks a different `failure_reason` (default `grader_timeout`). The workspace is the path in `notes` before the first `;`. A corrected row gets its new status, failure reason and check duration, plus `;regraded=<date>` appended to `condition` as provenance. Reports ignore that marker when grouping measurements. Rows whose workspace no longer exists are left unchanged and listed. `--dry-run` prints the changes and writes nothing. A real run first saves a backup beside the file as `<file>.bak-<timestamp>`.

For the Playground results file and its run, report, and publish commands, see the [nightly results guide](nightly-results.md).
