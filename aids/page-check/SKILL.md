---
name: page-check
description: Inspect a local web page with headless Chromium.
---

After you build or change the page, run `/opt/homebrew/Caskroom/miniforge/base/bin/python3 page_check.py` from the task folder. The script opens `index.html` in headless Chromium and prints JSON with canvas pixel activity, browser console errors, and requests to outside hosts. It blocks outside HTTP and WebSocket requests after recording them. It waits up to one second after page load before sampling. If Chromium cannot launch, fix the Playwright browser installation before continuing.

Use the report to find loading problems and missing canvas drawing. Fix problems in your page, then run the check again. This aid is for playground-build-v4 tasks. It does not know the task's grading rules.
