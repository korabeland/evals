import shutil
import subprocess

import cli
import resultslog


def test_run_results_option_writes_only_named_file(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    baseline = tmp_path / "results.csv"
    baseline.write_text("baseline\n")

    def stub_run(**kwargs):
        resultslog.append(kwargs["results_path"], {"run_id": "stub"})
        return 0

    monkeypatch.setattr(cli.runner, "run", stub_run)
    assert cli.main([
        "run", "--model", "stub-model", "--harness", "stub-harness",
        "--pack", "stub-pack", "--results", "playground-results.csv",
    ]) == 0

    assert baseline.read_text() == "baseline\n"
    assert resultslog.read(tmp_path / "playground-results.csv")[0]["run_id"] == "stub"


def test_runs_without_settings_save_to_a_file_git_ignores(tmp_path, monkeypatch):
    """Fault: a person's first runs join the published results, or wait to be committed."""
    received = {}

    def stub_run(**kwargs):
        received.update(kwargs)
        return 0

    monkeypatch.setattr(cli.runner, "run", stub_run)
    assert cli.main([
        "run", "--model", "stub-model", "--harness", "stub-harness", "--pack", "stub-pack",
    ]) == 0

    own = received["results_path"]
    assert own == cli.REPO_ROOT / "my-results.csv"
    # In a repository of its own: a ZIP download has none, and the computer's
    # own ignore list must not hide a missing line.
    subprocess.run(["git", "init", "--quiet", tmp_path], check=True)
    shutil.copy(cli.REPO_ROOT / ".gitignore", tmp_path)
    for path in (own, resultslog.aid_path(own)):
        assert subprocess.run(
            ["git", "-c", "core.excludesFile=/dev/null", "check-ignore", "--quiet", path.name], cwd=tmp_path,
        ).returncode == 0


def test_report_reads_named_results_file(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    received = {}

    def stub_report(**kwargs):
        received.update(kwargs)
        return 0

    monkeypatch.setattr(cli.report, "run", stub_report)
    assert cli.main(["report", "--results", "playground-results.csv"]) == 0

    assert received["path"] == tmp_path / "playground-results.csv"


def test_run_aid_routes_to_aid_results(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    received = []
    monkeypatch.setattr(cli.runner, "run", lambda **kw: received.append(kw) or 0)
    base = ["run", "--model", "m", "--harness", "pi", "--pack", "p"]

    assert cli.main(base + ["--aid", "self-check"]) == 0

    assert received[0]["aid"] == "self-check"
    assert received[0]["results_path"] is None
    assert cli.main(base + ["--aid", "self-check", "--results", "mine.csv"]) == 1
    assert "always write to their own file" in capsys.readouterr().err
    assert len(received) == 1
