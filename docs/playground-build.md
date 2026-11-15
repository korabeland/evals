# playground-build

`playground-build` version 3 measures whether an agent can build and verify a small multi-file Python tool from a short brief. It contains six independent tasks. Each grader runs hidden behavioral checks after the agent stops.

`playground-build-v4` is a separate nine-task pack for local, interactive 3D web pages inspired by Pascal's Playground rungs 1 to 3. Its browser graders reuse the `web-build` checks for visible canvas content, mouse input, animation, page errors, and remote requests. The reference scenes and deliberately broken scene are in `tests/fixtures/playground_build_v4/`.

Run and report v4 separately from the existing v3 measurements by using the Playground results file:

```sh
python3 cli.py run --model MODEL --harness HARNESS --pack playground-build-v4 --results playground-results.csv
python3 cli.py report --results playground-results.csv
```

For the Playground results file and its run, report, and publish commands, see the [nightly results guide](nightly-results.md).
