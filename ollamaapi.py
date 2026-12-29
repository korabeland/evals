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

import jobnames


def fetch_json(url: str, timeout: float = 3.0, headers: dict | None = None):
    """GET `url` and parse the response body as JSON."""
    req = urllib.request.Request(url, headers={**jobnames.headers(url), **(headers or {})})
    return _open_json(req, timeout, urllib.request.urlopen)


def fetch_json_direct(url: str, timeout: float = 3.0):
    """GET `url` without consulting configured HTTP proxies."""
    req = urllib.request.Request(url, headers=jobnames.headers(url))
    return _open_json(req, timeout, _direct_open)


def post_json(url: str, payload: dict, timeout: float, headers: dict | None = None):
    """POST `payload` as JSON to `url` and parse the response body as JSON."""
    return _post_json(url, payload, timeout, urllib.request.urlopen, headers)


def post_json_direct(url: str, payload: dict, timeout: float):
    """POST JSON without consulting configured HTTP proxies."""
    return _post_json(url, payload, timeout, _direct_open)


def _direct_open(req, timeout: float):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(req, timeout=timeout)


def _open_json(req, timeout: float, open_request):
    with open_request(req, timeout=timeout) as resp:
        return json.load(resp)


def _post_json(url: str, payload: dict, timeout: float, open_request, headers: dict | None = None):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", **jobnames.headers(url), **(headers or {})},
    )
    return _open_json(req, timeout, open_request)


def digest_map(payload: dict) -> dict[str, str]:
    return {
        model["name"]: model.get("digest", "")
        for model in payload.get("models", [])
        if isinstance(model, dict) and "name" in model
    }


def lookup_digest(digests: dict[str, str], tag: str) -> str:
    if tag in digests:
        return digests[tag]
    return digests.get(tag + ":latest", "")


def tag_matches(ps_name: str, tag: str, *, exact: bool = False) -> bool:
    """Tag match for /api/ps rows: exact name first, prefix as the fallback.

    exact=True accepts only the exact spelling (`tag`, or the bare-tag
    "name:latest" form Ollama lists). exact=False additionally accepts a
    prefix either way, because the ps listing may carry a more (or less)
    qualified spelling of the tag than the registry does ("qwen3:8b" vs
    "qwen3:8b-q4_K_M"), and an exact-only match would silently drop memory
    readings there. Deliberately NO bare base-name equality: that matched
    across quantizations/sizes of the same family (qwen3.5:9b-nvfp4 vs
    qwen3.5:4b-nvfp4) and attributed one model's memory to another.
    """
    if ps_name == tag or ps_name == tag + ":latest":
        return True
    if exact:
        return False
    return ps_name.startswith(tag) or tag.startswith(ps_name)


def size_vram_for_tag(ps_payload: dict, tag: str) -> int | None:
    """Find `tag`'s size_vram (in BYTES) in a GET /api/ps payload, or None.

    Walks the models[] list tolerating either "name" or "model" as the key
    (both spellings appear in the wild), and only accepts a numeric
    size_vram. Exact-first: if any row matches the tag exactly, only exact
    rows are considered - the prefix fallback only kicks in when no exact
    spelling is resident, so a same-family resident can't shadow the real
    model. Callers convert bytes to MB themselves.
    """
    named = [
        (m.get("name") or m.get("model") or "", m)
        for m in ps_payload.get("models", [])
        if isinstance(m, dict)
    ]
    matched = [m for name, m in named if tag_matches(name, tag, exact=True)]
    if not matched:
        matched = [m for name, m in named if tag_matches(name, tag)]
    for m in matched:
        size = m.get("size_vram")
        if isinstance(size, (int, float)):
            return int(size)
    return None
