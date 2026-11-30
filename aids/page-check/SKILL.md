---
name: page-check
description: Inspect a local web page with headless Chromium.
---

After you build or change the page, run `python3 page_check.py` from the task folder. The script opens `index.html` in headless Chromium and prints JSON with canvas pixel activity, browser console errors, and requests to outside hosts. It blocks outside requests after recording them. Pass another HTML path as an argument when needed.

Use the report to find loading problems and missing canvas drawing. Fix problems in your page, then run the check again. This is a general inspection aid. It does not know the task's grading rules.
