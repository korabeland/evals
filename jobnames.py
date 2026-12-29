"""The job name Ollama requests carry for Switchboard, the doorway in front of Ollama.

Switchboard knows a caller only by the exact name in its registry, so names are
copied from there (`name_tag` in switchboard.toml) and never built from a pack
id. Work with no registered name sends none, and its requests still go.
"""

from __future__ import annotations

import functools
import inspect
import os
import urllib.parse
from contextlib import contextmanager

HEADER = "X-Switchboard-Caller"
# Nightshift sets this for a night job that has its own registered name.
ENV = "SWITCHBOARD_CALLER"

_ANSWER_PACK = "evals-answer-pack/runner"
NAMES = {
    "coding-python": "evals-coding-python/runner",
    "coding-python-ladder": "evals-coding-python-ladder/runner",
    "playground-build": "evals-playground-build/runner",
    "playground-build-v4": "evals-playground-build-v4/runner",
    "playground-build-v5": "evals-playground-build-v5/runner",
    "playground-build-v5.1": "evals-playground-build-v5.1/runner",
    "web-build": "evals-web-build/runner",
    "classify": "evals-classify/runner",
    "speed": "evals-speed/runner",
    "tool": "evals-tool/runner",
    "ifbench": _ANSWER_PACK,
    "natural-plan-calendar-scheduling": _ANSWER_PACK,
}

_work: str | None = None


@contextmanager
def running(work: str):
    """Mark the pack or bench whose requests are being sent."""
    global _work
    previous, _work = _work, work
    try:
        yield
    finally:
        _work = previous


def for_pack(run):
    """Decorate a run function so its requests carry its `pack` argument's name."""
    signature = inspect.signature(run)

    @functools.wraps(run)
    def named(*args, **kwargs):
        with running(signature.bind(*args, **kwargs).arguments["pack"]):
            return run(*args, **kwargs)

    return named


def headers(url: str) -> dict[str, str]:
    """Headers naming the current job, for a request to `url`."""
    # Switchboard listens on this computer only; a hosted service gets no job name.
    if urllib.parse.urlsplit(url).hostname not in ("127.0.0.1", "localhost", "::1"):
        return {}
    name = os.environ.get(ENV, "").strip() or NAMES.get(_work)
    return {HEADER: name} if name else {}
