import pytest

import cli


@pytest.mark.parametrize(
    "flag,value",
    [
        ("--mini-request-timeout-s", "0"),
        ("--mini-request-timeout-s", "-1"),
        ("--mini-request-timeout-s", "abc"),
        ("--t1-agent-timeout-s", "0"),
        ("--t1-agent-timeout-s", "-1"),
        ("--t1-agent-timeout-s", "abc"),
        ("--t2-agent-timeout-s", "0"),
        ("--t2-agent-timeout-s", "-1"),
        ("--t2-agent-timeout-s", "abc"),
    ],
)
def test_timeout_options_reject_non_positive_or_non_numeric_values(flag, value, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.build_parser().parse_args(
            ["run", "--model", "m", "--harness", "mini-swe-agent", "--pack", "p", flag, value]
        )
    assert exc.value.code == 2
    assert "must be a positive integer number of seconds" in capsys.readouterr().err


def test_thinking_option_accepts_only_on_or_off(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.build_parser().parse_args(
            ["run", "--model", "m", "--harness", "pi", "--pack", "p", "--thinking", "medium"]
        )
    assert exc.value.code == 2
    error = capsys.readouterr().err
    assert "invalid choice" in error
    assert all(choice in error for choice in ("on", "off"))


@pytest.mark.parametrize("extra,expected", [([], False), (["--mini-failfast-after-cancel"], True)])
def test_cli_exposes_mini_failfast_after_cancel(monkeypatch, extra, expected):
    seen = {}
    monkeypatch.setattr(cli.runner, "run", lambda **kwargs: seen.update(kwargs) or 0)
    assert cli.main(["run", "--model", "m", "--harness", "mini-swe-agent", "--pack", "p"] + extra) == 0
    assert seen["mini_failfast_after_cancel"] is expected
