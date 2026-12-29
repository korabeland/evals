import pytest

import jobnames
import runner
import settings


@pytest.fixture(autouse=True)
def ignore_user_settings(monkeypatch, tmp_path_factory):
    missing = tmp_path_factory.mktemp("no-settings") / "settings.toml"
    monkeypatch.setattr(settings, "DEFAULT_PATH", missing)


@pytest.fixture(autouse=True)
def ignore_night_job_name(monkeypatch):
    monkeypatch.delenv(jobnames.ENV, raising=False)


@pytest.fixture(autouse=True)
def inject_test_harness_launcher(monkeypatch, request):
    if "real_sandbox_launcher" in request.fixturenames:
        return
    monkeypatch.setattr(runner.sandboxing, "command", lambda argv, env, ws, name: argv)


@pytest.fixture(autouse=True)
def skip_run_preflight(monkeypatch, request):
    if "real_preflight" in request.fixturenames:
        return
    monkeypatch.setattr(runner.setup_check, "check_for_run", lambda **kwargs: [])


@pytest.fixture
def real_sandbox_launcher():
    pass


@pytest.fixture
def real_preflight():
    pass
