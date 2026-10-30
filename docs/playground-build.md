# playground-build

`playground-build` measures whether an agent can build and verify a small multi-file Python tool from a short brief. It contains six independent tasks. Each grader runs hidden behavioral checks after the agent stops.

Keep these runs in the Playground results partition:

```sh
python3 cli.py run --model MODEL --harness pi --pack playground-build --results playground-results.csv
python3 cli.py report --results playground-results.csv
python3 cli.py publish-results --results playground-results.csv
```

Replace `pi` with another registered harness when needed. Always pass the same `--results playground-results.csv` path to the run, report, and publish commands. The default `results.csv` remains for other packs.
