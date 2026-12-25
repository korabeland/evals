"""The scorecard page, read in a browser with no network, as `cli.py view` opens it.

The rows in fixtures/scorecard are copies of saved results. The intents come from
the plan for a results viewer other people can use.
"""
import csv
from pathlib import Path
import shlex
import shutil
import subprocess

from playwright.sync_api import expect, sync_playwright
import pytest

import cli
import config
import resultslog
import settings

ROWS = Path(__file__).parent / "fixtures" / "scorecard"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    repo = tmp_path / "evals"
    subprocess.run(["git", "init", "--quiet", "--initial-branch=main", str(repo)], check=True)
    monkeypatch.setattr(cli, "REPO_ROOT", repo)
    monkeypatch.setattr(resultslog, "DEFAULT_PATH", repo / "results.csv")
    return repo


def commit(repo):
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
         "commit", "--quiet", "--allow-empty", "-m", "results"],
        cwd=repo, check=True,
    )


def saved(name):
    with (ROWS / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


@pytest.fixture
def view(repo, browser, monkeypatch):
    """Run `cli.py view` and open the address it hands to the person's browser."""
    context = browser.new_context(offline=True)
    page = context.new_page()
    problems, requests, opened = [], [], []
    page.on("console", lambda message: problems.append(message.text))
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.on("request", lambda request: requests.append(request.url))
    monkeypatch.setattr("webbrowser.open", lambda address: opened.append(address) or True)

    def run(*args):
        before = {path: path.read_bytes() for path in repo.glob("*.csv")}
        assert cli.main(["view", *args]) == 0
        assert {path: path.read_bytes() for path in repo.glob("*.csv")} == before
        page.goto(opened[-1])
        return page

    yield run
    context.close()
    assert problems == []
    assert requests == opened


def score(page, model, agent):
    column = page.locator("#score thead th").all_inner_texts().index(agent)
    return page.locator("#score tbody tr").filter(has_text=model).locator("th, td").nth(column).get_by_role("button")


def test_own_results_open_first_and_are_never_added_to_published_ones(repo, view):
    """Fault: 6 own runs and the 6 published ones with the same settings read as 9 of 12."""
    shutil.copy(ROWS / "published.csv", repo / "results.csv")
    commit(repo)
    for row in saved("own.csv"):
        resultslog.append(repo / "results.csv", row)

    page = view()

    expect(page.get_by_role("button", name="Your results")).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#score tbody button")).to_have_count(1)
    expect(score(page, "ornith-1.5:9b", "Pi")).to_contain_text("5 of 6")
    page.get_by_role("button", name="Published results").click()
    expect(score(page, "ornith-1.5:9b", "Pi")).to_contain_text("4 of 6")


@pytest.mark.parametrize("own_files", [
    ("my-results.csv", "aid-my-results.csv", "results-ifbench.csv"),
    ("team-results.csv", "aid-team-results.csv", "results-ifbench.csv"),
], ids=["no-settings", "file-named-in-settings"])
def test_a_download_without_history_keeps_its_published_results_apart(repo, view, monkeypatch, own_files):
    """Fault: in a copy from a ZIP download, the results it came with read as the person's own,
    or the person's own runs, aided runs or answer pack runs read as published."""
    shutil.rmtree(repo / ".git")
    monkeypatch.setattr(resultslog, "DEFAULT_PATH", repo / "my-results.csv")
    shutil.copy(ROWS / "published.csv", repo / "results.csv")
    if own_files[0] != "my-results.csv":
        settings.DEFAULT_PATH.write_text(f'results_file = "{repo / own_files[0]}"\n')

    page = view()

    expect(score(page, "ornith-1.5:9b", "Pi")).to_contain_text("4 of 6")
    page.get_by_role("button", name="Your results").click()
    expect(page.get_by_role("heading", name="You have no results yet")).to_be_visible()

    # A run in such a copy records no commit, unless the copy lies inside another
    # Git folder: then it records that folder's, like the rows left as saved here.
    *rows, last = saved("own.csv")
    for number, row in enumerate(rows):
        resultslog.append(repo / own_files[number % 3], row)
    resultslog.append(repo / "one-off-results.csv", {**last, "suite_commit": ""})

    page = view()

    expect(score(page, "ornith-1.5:9b", "Pi")).to_contain_text("5 of 6")
    page.get_by_role("button", name="Published results").click()
    expect(score(page, "ornith-1.5:9b", "Pi")).to_contain_text("4 of 6")


def test_only_the_newest_settings_make_the_score(repo, view):
    """Faults: older settings pooled into the score or lost, errors counted as failures,
    and runs with a self-check aid replacing the plain score."""
    shutil.copy(ROWS / "published.csv", repo / "results.csv")
    shutil.copy(ROWS / "aided.csv", repo / "aid-results.csv")
    for row in saved("own.csv"):
        resultslog.append(repo / "results.csv", row)
    commit(repo)

    page = view()

    page.get_by_label("Task set").select_option("Coding tasks, version 2")
    newest = score(page, "ornith-1.5:9b", "Pi")
    # 95% Wilson interval of 9 in 12, worked out by hand: 0.468 to 0.911.
    expect(newest).to_have_accessible_name("ornith-1.5:9b with Pi: 75%, 9 of 12. Likely between 47% and 91%")
    errors = score(page, "ornith-1.5:9b", "Qwen-Code")
    expect(errors).to_have_text("no score, 6 errors")

    runs = page.locator("#list tbody tr")
    errors.click()
    expect(runs).to_have_count(6)
    newest.focus()
    page.keyboard.press("Enter")
    expect(runs).to_have_count(12)
    page.get_by_role("button", name="Only failures").click()
    expect(runs).to_have_count(3)
    page.get_by_role("button", name="5 of 6 (2026-10-05)").click()
    expect(runs).to_have_count(6)
    expect(page.locator("#summary")).to_contain_text("Not part of the score above. Different: run rules")

    page.get_by_label("Task set").select_option("Coding ladder tier 1, version 1")
    expect(score(page, "qwen3.6-35b-a3b", "Pi")).to_contain_text("5 of 5")
    expect(score(page, "qwen3.6-35b-a3b", "Pi + self-check")).to_contain_text("3 of 5")


def test_text_from_results_never_runs_and_never_names_the_account(repo, view):
    """Fault: a model's output, saved as a reason or note, runs as code in the reader's browser,
    or a saved home folder path shows who ran it."""
    commit(repo)
    attack = "</script><script>document.title = 'taken over'</script><img src=x onerror=\"document.title = 'taken over'\">"
    row = saved("own.csv")[0] | {
        "model_tag": attack, "harness": attack, "task": attack, "status": "fail",
        "failure_reason": attack, "notes": f"{attack} at /Users/ada/evals/out.py",
    }
    resultslog.append(repo / "results.csv", row)

    page = view()

    expect(page).to_have_title("Evals scorecard")
    expect(page.locator("#score tbody th")).to_have_text(attack)
    page.get_by_text("Run notes").click()
    expect(page.locator("#list details p")).to_contain_text(f"{attack} at ~/evals/out.py")
    expect(page.locator("img")).to_have_count(0)
    assert "ada" not in page.content()


def test_no_results_names_a_command_that_works(repo, view):
    """Fault: a first-time user meets a blank page, or a command naming a model that is gone."""
    commit(repo)

    page = view()

    expect(page.get_by_role("heading", name="You have no results yet")).to_be_visible()
    command = shlex.split(page.locator("#command").inner_text())
    assert command[:3] == ["uv", "run", "cli.py"]
    args = cli.build_parser().parse_args(command[3:])
    assert args.command == "run"
    assert set(args.model) <= set(config.load_models(cli.DEFAULT_MODELS_TOML))
    assert set(args.harness) <= set(config.HARNESSES)


def test_a_build_machine_gets_the_page_at_its_path_without_a_browser(repo, monkeypatch):
    """Fault: publishing the page from a workflow stops on a browser or writes it elsewhere."""
    commit(repo)
    monkeypatch.setattr("webbrowser.open", lambda address: pytest.fail("opened a browser"))

    assert cli.main(["view", "--no-open", "--out", "site/index.html"]) == 0

    assert "Evals scorecard" in (repo / "site" / "index.html").read_text(encoding="utf-8")
