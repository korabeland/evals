---
name: page-check
description: Inspect a local web page with headless Chromium.
---

After you build or change the page, run `/opt/homebrew/Caskroom/miniforge/base/bin/python3 page_check.py` from the task folder. The script opens `index.html` in headless Chromium and prints JSON with each canvas's non-transparent pixel count and whether its bitmap changed between samples, browser console errors, and requests to outside origins. It blocks outside HTTP and WebSocket requests after recording them. It waits one second after page load, then samples each canvas three times. If Chromium cannot launch, fix the Playwright browser installation before continuing.

Use the report to find loading problems and missing canvas drawing. Fix problems in your page, then run the check again. This aid is for playground-build-v4 tasks. It does not know the task's grading rules.
