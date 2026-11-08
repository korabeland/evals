import pytest

import runner


@pytest.fixture(autouse=True)
def inject_test_harness_launcher(monkeypatch, request):
    if "real_sandbox_launcher" in request.fixturenames:
        return
    monkeypatch.setattr(runner.sandboxing, "command", lambda argv, env, ws, name: argv)


@pytest.fixture
def real_sandbox_launcher():
    pass
