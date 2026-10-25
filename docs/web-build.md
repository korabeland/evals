# Web-build task pack

`web-build` measures whether an agent can create a local interactive page with
separate HTML, CSS, and JavaScript files. Its four tasks progress from a static
canvas illustration to animation, mouse-controlled perspective, and an ASCII
Pascal's Triangle pyramid. The tasks use Canvas 2D and require no runtime
network resources or vendored libraries.

The graders open each page in headless Chromium. They check that the page
loads, the canvas has visible pixel variation, browser errors are absent, and
no HTTP(S) request leaves localhost. The last two tasks also require a
scripted mouse drag to change the rendered pixels. Each grader has a
45-second timeout. WebSocket requests are not checked: Playwright's context
WebSocket route hangs on the controlled remote-request fixture, so only HTTP
remote requests are blocked and recorded.

Install the optional pinned browser dependency and its Chromium build once:

```sh
python3 -m pip install -r requirements-browser.txt
python3 -m playwright install chromium
```

The test suite installs that dependency and browser in CI. Tests use only
checked-in fixtures and stub models; they never call a model service.

Use a separate results file for every web-build run and report:

```sh
python3 cli.py run --model MODEL --harness HARNESS --pack web-build --results playground-results.csv
python3 cli.py report --results playground-results.csv
```

This keeps web-build rows out of `results.csv`. Do not append rows to either
results file when changing the pack; overnight model runs happen separately.
