"""Small shared vocabulary for talking to the Ollama HTTP API.

This module exists because runner.py and the direct-call benches both need
the same three things — a urllib GET/POST that returns parsed JSON, the
fuzzy tag matcher for /api/ps rows, and the /api/ps walk that finds a
model's size_vram — and the benches must not depend on runner (a bench is
deliberately runner-free: no harness, no workspace, no matrix loop). A
neutral module both sides import keeps the knowledge in one place without
creating that dependency.
"""

from __future__ import annotations

import json
import urllib.request


def fetch_json(url: str, timeout: float = 3.0):
    """GET `url` and parse the response body as JSON."""
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.load(resp)


def post_json(url: str, payload: dict, timeout: float):
    """POST `payload` as JSON to `url` and parse the response body as JSON."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def tag_matches(ps_name: str, tag: str) -> bool:
    """Fuzzy tag match for /api/ps rows: prefix either way, or same base name.

    Ollama's ps listing may carry a more (or less) qualified spelling of the
    tag than the registry does ("qwen3:8b" vs "qwen3:8b-q4_K_M"), so an exact
    == would silently drop memory readings.
    """
    return (
        ps_name.startswith(tag)
        or tag.startswith(ps_name)
        or ps_name.split(":")[0] == tag.split(":")[0]
    )


def size_vram_for_tag(ps_payload: dict, tag: str) -> int | None:
    """Find `tag`'s size_vram (in BYTES) in a GET /api/ps payload, or None.

    Walks the models[] list tolerating either "name" or "model" as the key
    (both spellings appear in the wild), matches via tag_matches, and only
    accepts a numeric size_vram. Callers convert bytes to MB themselves.
    """
    for m in ps_payload.get("models", []):
        if not isinstance(m, dict):
            continue
        name = m.get("name") or m.get("model") or ""
        if not tag_matches(name, tag):
            continue
        size = m.get("size_vram")
        if isinstance(size, (int, float)):
            return int(size)
    return None
