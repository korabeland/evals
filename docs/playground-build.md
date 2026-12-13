# playground-build

`playground-build` version 3 measures whether an agent can build and verify a small multi-file Python tool from a short brief. It contains six independent tasks. Each grader runs hidden behavioral checks after the agent stops.

`playground-build-v4` is a separate nine-task pack for local, interactive 3D web pages inspired by Pascal's Playground rungs 1 to 3. Its browser graders reuse the `web-build` checks for visible canvas content, mouse input, animation, page errors, and remote requests. The v4 animation check is looser than web-build's: the page is sampled every 240 ms for up to 1.2 seconds, and at least 1% of the drawn pixels must change between any two samples (web-build requires 5%). A single repaint inside the animation window counts as a change, because the v4 prompts allow a small animated region such as a glow or a boat. The animation check measures motion driven by page script; a canvas animated only by CSS can fail even when it visibly moves. A glow which pulses only in a smooth halo around static content is a known miss. A static canvas that resizes its backing store without changing its displayed size can shift the sample grid and register as motion. A page that does not change at all, or changes by less than 1%, still fails with `animation_not_observed`. The reference scenes and deliberately broken scene are in `tests/fixtures/playground_build_v4/`.

Run and report v4 separately from the existing v3 measurements by using the Playground results file:

```sh
python3 cli.py run --model MODEL --harness HARNESS --pack playground-build-v4 --results playground-results.csv
python3 cli.py report --results playground-results.csv
```

## playground-build-v5

`playground-build-v5` is a new pack built from the captain's ratings of the v4 pages. v4 stays a closed series: its task files, results and runs are unchanged. v5 has eight tasks (t1 t2 t3 t4 t5 t6 t8 t9; there is no t7). It is not registered in nightshift and nothing schedules it.

Run v5 into its own results file, then report from that file:

```sh
python3 cli.py run --model MODEL --harness HARNESS --pack playground-build-v5 --results playground-v5-results.csv
python3 cli.py report --results playground-v5-results.csv
```

| Task | v5 |
|---|---|
| t1 triangle orbit, t9 rival helm | Word for word from v4 (anchors), plus the stop line below. |
| t2 pyramid controls | Replaces depth lights: centred pyramid, mouse-wheel zoom, controls for spacing and colour. Pulsing lights optional. |
| t3 row scrubber | v4 task plus centring, zoom, a short fly-in on open, and a subtle background. |
| t4 open water boat | Replaces the bottle: boat and wake on open water, seen from a high, near top-down angle. |
| t5 bearing control | Wind control on open water with a readable wind arrow. |
| t6 sail trim | Open water; keeps heel, sail shape and wake. |
| t8 race course | Top-down course: buoys, two boats rounding the marks, a clock, no sky flags. |

Every v5 prompt ends with "Finish when the three files are written. No closing summary is needed."

The v5-specific options are separate; the longer animation window applies to v4, v5, and web-build:

- **G1, grade late files.** `grade_late_timeouts = true` in the pack's `pack.toml`. When the 300 s agent limit hits and all three files are on disk, the runner grades them and appends `;finished_late=1` to the row's `condition`. An attempt with a missing file stays a plain `timeout` failure. Reports ignore the marker when grouping, so late and in-time attempts share a cell; filter on the marker to tell them apart.
- **G3, the animation check** stays at 1% of drawn pixels and means only "the page is not frozen". The captain's motion score measures motion quality.
- **G4, check after use.** After the last drag the page must still draw something (`blank_after_input`). Browser errors already fail a page at any point. This is the `check_after_input` option of `grade()` in `tasks/web_build/grader_support.py`; each v5 `grade.py` turns it on.
- **G2, wait for eased drag response: not adopted.** A dry re-grade of the 124 saved v4 pages showed a 1 second wait after each drag fixes 4 of the 8 pages named for it, not all 8. The page 35b-s1-t4-a1 never moves more than 1.6% of the page on any drag, so it also fails the "any one drag clearly changes the page" variant. The blank pages still fail under every variant. The full table is in the v5 task data (`regrade.md`).

## playground-build-v5.1

`playground-build-v5.1` is v5 plus one task note, kept as a separate pack so its results never mix with v5. The note is added to every prompt just before the closing stop line: "Make the response to input easy to see. A mouse drag must visibly change a large part of the scene, not just a small corner of it." It tests the finding that in every Qwen 4 set on v5 the most common failure was no response to the first input. The observed 0.6 to 3.1% whole-canvas change per drag is a separate measurement from the grader's 3% cutoff, which counts changed points among sampled points with visible local contrast. Everything else is identical to v5: the eight tasks, task settings, `grade.py` files, the 3% bar and 1,000 ms settle, and `grade_late_timeouts = true`. The v5 pack and its results are untouched. It is not registered in nightshift and nothing schedules it.

Run v5.1 into its own results file. Its rows use the `playground-build-v5.1` pack name:

```sh
python3 cli.py run --model MODEL --harness HARNESS --pack playground-build-v5.1 --results playground-v5-1-results.csv
python3 cli.py report --results playground-v5-1-results.csv
```

## Captain ratings

The captain's scores live in `ratings.csv` in the repo root, never in a results file. One row per rated page: `run_id`, `model_tag`, `harness`, `task`, `repetition_index` (these five find the result row), `fingerprint` (hash of the three page files), `rater`, `date`, `motion` (0 to 5), `overall` (1 to 5, blank when not given) and `note`.

Create the file once from the older `captain-ratings.json`:

```sh
python3 cli.py convert-ratings --ratings-json captain-ratings.json --page-map page-map.json --pages-dir PAGES_DIR --out ratings.csv --date YYYY-MM-DD
```

`page-map.json` lists each page id with its `run_id`, `model_tag`, `harness`, `task` and `repetition_index`. `PAGES_DIR` holds one folder per page id. A missing page file is recorded in the fingerprint, distinct from an empty file. Every mapped page folder must exist. The command refuses to overwrite an existing file. Do not commit the live `ratings.csv` to this repository.

`python3 cli.py report` reads `ratings.csv` when it exists (`--ratings PATH` picks another file) and adds, for each Playground pack, model and task, a line such as `41% pass, overall 2.1 (24 rated)`. A model and task with fewer than 5 rated pages (`MIN_RATED` in `ratings.py`), including zero ratings or a missing ratings file, shows `not enough ratings` instead of an average. Pages with no overall score are not counted as rated. JSON output gains a `ratings` key.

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
