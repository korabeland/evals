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


def test_run_default_results_path_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(resultslog, "DEFAULT_PATH", tmp_path / "results.csv")
    received = {}

    def stub_run(**kwargs):
        received.update(kwargs)
        return 0

    monkeypatch.setattr(cli.runner, "run", stub_run)
    assert cli.main([
        "run", "--model", "stub-model", "--harness", "stub-harness", "--pack", "stub-pack",
    ]) == 0

    assert received["results_path"] == tmp_path / "results.csv"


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
    monkeypatch.setattr(resultslog, "AID_PATH", tmp_path / "aid-results.csv")
    received = []
    monkeypatch.setattr(cli.runner, "run", lambda **kw: received.append(kw) or 0)
    base = ["run", "--model", "m", "--harness", "pi", "--pack", "p"]

    assert cli.main(base + ["--aid", "self-check"]) == 0

    assert received[0]["aid"] == "self-check"
    assert received[0]["results_path"] is None
    assert cli.main(base + ["--aid", "self-check", "--results", "mine.csv"]) == 1
    assert "always write to aid-results.csv" in capsys.readouterr().err
    assert len(received) == 1
