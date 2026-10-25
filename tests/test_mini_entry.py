import runpy
import json
import sys
import types
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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

    class Model:
        def __init__(self, **kwargs):
            self.model_kwargs = kwargs["model_kwargs"]
            self.abort_exceptions = []

    for name, attribute, value in [
        ("minisweagent.agents.default", "DefaultAgent", Agent),
        ("minisweagent.environments.local", "LocalEnvironment", lambda **kwargs: object()),
        ("minisweagent.models.litellm_textbased_model", "LitellmTextbasedModel", Model),
    ]:
        module = types.ModuleType(name)
        setattr(module, attribute, value)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setitem(sys.modules, "litellm", types.SimpleNamespace(Timeout=type("Timeout", (Exception,), {})))
    monkeypatch.setattr(sys, "argv", ["mini_entry.py", "m", "http://local", "task"])
    monkeypatch.setenv("EVAL_MINI_REQUEST_TIMEOUT_S", "120")
    callbacks = []
    monkeypatch.setattr("atexit.register", callbacks.append)
    entry = runpy.run_path(str(Path(__file__).resolve().parent.parent / "harnesses" / "mini_entry.py"))
    try:
        assert entry["main"]() == expected
    finally:
        for callback in callbacks:
            callback()


def test_mini_request_timeout_reaches_delayed_http_request(monkeypatch, tmp_path):
    class DelayedHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            time.sleep(1.2)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), DelayedHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EVAL_MINI_REQUEST_TIMEOUT_S", "1")
    monkeypatch.setattr(sys, "argv", ["mini_entry.py", "m", f"http://127.0.0.1:{server.server_port}", "task"])
    callbacks = []
    monkeypatch.setattr("atexit.register", callbacks.append)
    observed = {}

    class Agent:
        def __init__(self, model, *_args, **_kwargs):
            self.model = model

        def run(self, _prompt):
            request = urllib.request.Request(self.model.model_kwargs["api_base"], data=b"{}")
            try:
                urllib.request.urlopen(request, timeout=self.model.model_kwargs["timeout"])
            except (TimeoutError, urllib.error.URLError) as exc:
                observed["error"] = exc
            return {"exit_status": "Submitted"}

    class Model:
        def __init__(self, **kwargs):
            self.model_kwargs = kwargs["model_kwargs"]
            self.abort_exceptions = []
            observed["timeout"] = self.model_kwargs["timeout"]

    for name, attribute, value in [
        ("minisweagent.agents.default", "DefaultAgent", Agent),
        ("minisweagent.environments.local", "LocalEnvironment", lambda **kwargs: object()),
        ("minisweagent.models.litellm_textbased_model", "LitellmTextbasedModel", Model),
    ]:
        module = types.ModuleType(name)
        setattr(module, attribute, value)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setitem(sys.modules, "litellm", types.SimpleNamespace(Timeout=type("Timeout", (Exception,), {})))
    entry = runpy.run_path(str(Path(__file__).resolve().parent.parent / "harnesses" / "mini_entry.py"))
    try:
        assert entry["main"]() == 0
        assert observed["timeout"] == 1
        assert isinstance(observed["error"], (TimeoutError, urllib.error.URLError))
    finally:
        for callback in callbacks:
            callback()
        server.shutdown()
        server.server_close()


def test_mini_entry_records_only_litellm_timeout(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EVAL_MINI_REQUEST_TIMEOUT_S", "7")
    monkeypatch.setattr(sys, "argv", ["mini_entry.py", "m", "http://local", "task"])
    callbacks = []
    monkeypatch.setattr("atexit.register", callbacks.append)
    observed = {}

    class Timeout(Exception):
        pass

    class Agent:
        def __init__(self, *_args, **_kwargs):
            pass

        def run(self, _prompt):
            raise Timeout("socket read timed out")

    class Model:
        def __init__(self, **kwargs):
            self.model_kwargs = kwargs["model_kwargs"]
            self.abort_exceptions = []
            observed["model_kwargs"] = self.model_kwargs
            observed["abort_exceptions"] = self.abort_exceptions

    for name, attribute, value in [
        ("minisweagent.agents.default", "DefaultAgent", Agent),
        ("minisweagent.environments.local", "LocalEnvironment", lambda **kwargs: object()),
        ("minisweagent.models.litellm_textbased_model", "LitellmTextbasedModel", Model),
    ]:
        module = types.ModuleType(name)
        setattr(module, attribute, value)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setitem(sys.modules, "litellm", types.SimpleNamespace(Timeout=Timeout))
    entry = runpy.run_path(str(Path(__file__).resolve().parent.parent / "harnesses" / "mini_entry.py"))
    try:
        assert entry["main"]() == 3
        events = [json.loads(line) for line in (tmp_path / "mini_lifecycle.jsonl").read_text().splitlines()]
        timeout = next(event for event in events if event["event"] == "request_timeout")
        assert timeout["limit_s"] == 7
        assert timeout["error_type"] == "Timeout"
        assert observed["model_kwargs"]["max_retries"] == 0
        assert observed["abort_exceptions"] == [Timeout]
    finally:
        for callback in callbacks:
            callback()


def test_mini_entry_does_not_relabel_unrelated_exception(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["mini_entry.py", "m", "http://local", "task"])
    callbacks = []
    monkeypatch.setattr("atexit.register", callbacks.append)

    class Timeout(Exception):
        pass

    class Agent:
        def __init__(self, *_args, **_kwargs):
            pass

        def run(self, _prompt):
            raise RuntimeError("authentication failed")

    class Model:
        def __init__(self, **kwargs):
            self.model_kwargs = kwargs["model_kwargs"]
            self.abort_exceptions = []

    for name, attribute, value in [
        ("minisweagent.agents.default", "DefaultAgent", Agent),
        ("minisweagent.environments.local", "LocalEnvironment", lambda **kwargs: object()),
        ("minisweagent.models.litellm_textbased_model", "LitellmTextbasedModel", Model),
    ]:
        module = types.ModuleType(name)
        setattr(module, attribute, value)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setitem(sys.modules, "litellm", types.SimpleNamespace(Timeout=Timeout))
    entry = runpy.run_path(str(Path(__file__).resolve().parent.parent / "harnesses" / "mini_entry.py"))
    try:
        with pytest.raises(RuntimeError, match="authentication failed"):
            entry["main"]()
        assert not (tmp_path / "mini_lifecycle.jsonl").read_text().count('"event": "request_timeout"')
    finally:
        for callback in callbacks:
            callback()


@pytest.mark.parametrize("timeout", ["1.5", "1e2"])
def test_mini_request_timeout_rejects_non_integer_values(monkeypatch, tmp_path, timeout):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EVAL_MINI_REQUEST_TIMEOUT_S", timeout)
    monkeypatch.setattr(sys, "argv", ["mini_entry.py", "m", "http://local", "task"])
    entry = runpy.run_path(str(Path(__file__).resolve().parent.parent / "harnesses" / "mini_entry.py"))
    with pytest.raises(ValueError):
        entry["main"]()
