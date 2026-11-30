---
name: page-check
description: Inspect a local web page with headless Chromium.
---

After you build or change the page, run `/opt/homebrew/Caskroom/miniforge/base/bin/python3 page_check.py` from the task folder. The script opens `index.html` in headless Chromium and prints JSON with each canvas's dimensions and non-transparent pixel count, browser console errors, and requests to outside origins. It blocks outside HTTP and WebSocket requests after recording them. It waits one second after page load, then samples each canvas once.

The report observes requests made by the page. It does not observe requests made by web workers or service workers.

Use the report to find loading problems and missing canvas drawing. Fix problems in your page, then run the check again. This aid is for playground-build-v4 tasks. It does not know the task's grading rules.
