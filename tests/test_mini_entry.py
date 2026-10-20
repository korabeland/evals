import runpy
import sys
import types
from pathlib import Path

import pytest


@pytest.mark.parametrize("status,expected", [
    ("Submitted", 0), ("LimitsExceeded", 2), ("RepeatedFormatError", 2),
    ("TimeExceeded", 2), ("UnexpectedFailure", 1),
])
def test_mini_entry_distinguishes_explicit_termination(monkeypatch, tmp_path, status, expected):
    monkeypatch.chdir(tmp_path)
    class Agent:
        def __init__(self, *args, **kwargs):
            pass

        def run(self, prompt):
            return {"exit_status": status}

    for name, attribute, value in [
        ("minisweagent.agents.default", "DefaultAgent", Agent),
        ("minisweagent.environments.local", "LocalEnvironment", lambda **kwargs: object()),
        ("minisweagent.models.litellm_textbased_model", "LitellmTextbasedModel", lambda **kwargs: object()),
    ]:
        module = types.ModuleType(name)
        setattr(module, attribute, value)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(sys, "argv", ["mini_entry.py", "m", "http://local", "task"])
    callbacks = []
    monkeypatch.setattr("atexit.register", callbacks.append)
    entry = runpy.run_path(str(Path(__file__).resolve().parent.parent / "harnesses" / "mini_entry.py"))
    try:
        assert entry["main"]() == expected
    finally:
        for callback in callbacks:
            callback()
