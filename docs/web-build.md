# Web-build task pack

`web-build` measures whether an agent can create a local interactive page with
separate HTML, CSS, and JavaScript files. Its four tasks progress from a static
canvas illustration to animation, mouse-controlled perspective, and an ASCII
Pascal's Triangle pyramid. The tasks use Canvas 2D and require no runtime
network resources or vendored libraries.

The graders open each page in headless Chromium. They check that the page
loads, the canvas has visible pixel variation, browser errors are absent, and
no HTTP(S) or WebSocket request leaves localhost. The animated orbit task
requires observable animation, and the last two tasks require a scripted
mouse drag to change the rendered pixels. The browser check stops after 120
seconds and the grader as a whole after 150. The limit is generous because
unattended runs can execute at background priority, where a good page can take more than
30 seconds to check. Rows saved with `grader_timeout` under the earlier
30-second limit stay as they are; `cli.py recheck` can regrade one whose
workspace still exists.

Install the optional pinned browser dependency and its Chromium build once:

```sh
python3 -m pip install -r requirements-browser.txt
python3 -m playwright install chromium
```

The test suite installs that dependency and browser in CI. Tests use only
checked-in fixtures and stub models; they never call a model service.

Run the pack, then report on it alone:

```sh
python3 cli.py run --model MODEL --harness HARNESS --pack web-build
python3 cli.py report --pack web-build
```
