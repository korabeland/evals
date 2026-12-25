"""Read-only environment readiness checks for `cli.py check` and `runner.run`.

Every check reports a status, a short detail string, and (when missing) the
exact command to fix it. Nothing here installs packages, pulls models, or
starts services.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import config
import grading
import harnesses
import ollamaapi
import settings

DEFAULT_MODEL = "ornith-1.5-9b"
DEFAULT_HARNESS = "pi"
DEFAULT_UPSTREAM = "http://127.0.0.1:11434"
MIN_PYTHON = (3, 11)
API_TIMEOUT_S = 3.0

BROWSER_PACKS = frozenset({
    "web-build",
    "playground-build-v4",
    "playground-build-v5",
    "playground-build-v5.1",
})

HARNESS_FIX_COMMANDS: dict[str, str] = {
    "pi": "npm install -g @earendil-works/pi-coding-agent",
    "qwen-code": "npm install -g @qwen-code/qwen-code",
    "claude-code": "curl -fsSL https://claude.ai/install.sh | bash",
    "goose": "brew install block-goose-cli",
    "opencode": "brew install anomalyco/tap/opencode",
    "mini-swe-agent": (
        "uv venv .venv-mini && uv pip install --python .venv-mini/bin/python "
        "-r requirements-mini.txt"
    ),
}


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str
    fix: str = ""
    required: bool = True


def _ollama_binary() -> str | None:
    override = settings.load_settings().programs.get("ollama")
    if override:
        p = Path(override)
        return override if p.is_file() and os.access(p, os.X_OK) else None
    return shutil.which("ollama")


def _probe_ollama_tags(upstream: str, headers: dict | None = None) -> tuple[bool, dict[str, str], str]:
    """Return (reachable, digest_map, error_detail)."""
    url = upstream.rstrip("/") + "/api/tags"
    try:
        if headers:
            payload = ollamaapi.fetch_json(url, timeout=API_TIMEOUT_S, headers=headers)
        else:
            payload = ollamaapi.fetch_json_direct(url, timeout=API_TIMEOUT_S)
        return True, ollamaapi.digest_map(payload), ""
    except Exception as exc:
        return False, {}, str(exc) or type(exc).__name__


def check_python(*, required: bool = True) -> CheckResult:
    ver = ".".join(str(p) for p in sys.version_info[:3])
    if sys.version_info[:2] >= MIN_PYTHON:
        return CheckResult("python", True, ver, required=required)
    return CheckResult(
        "python",
        False,
        f"{ver} (need 3.11 or newer)",
        fix="uv python install 3.13 && uv run cli.py check",
        required=required,
    )


def check_ollama(
    upstream: str = DEFAULT_UPSTREAM,
    *,
    required: bool = True,
    headers: dict | None = None,
) -> tuple[CheckResult, dict[str, str]]:
    reachable, digests, _err = _probe_ollama_tags(upstream, headers=headers)
    if reachable:
        return CheckResult("ollama", True, f"reachable at {upstream}", required=required), digests
    if _ollama_binary() is None:
        return (
            CheckResult(
                "ollama",
                False,
                "not installed",
                fix="brew install --cask ollama",
                required=required,
            ),
            {},
        )
    return (
        CheckResult(
            "ollama",
            False,
            f"not running at {upstream}",
            fix="open -a Ollama",
            required=required,
        ),
        {},
    )


def check_model(
    entry: config.ModelEntry | None,
    *,
    ollama_ok: bool,
    digests: dict[str, str],
    required: bool = True,
    label: str | None = None,
) -> CheckResult:
    if entry is None:
        return CheckResult(
            "model",
            False,
            f"unknown model {label!r}" if label else "no model configured",
            fix="uv run cli.py check --model ornith-1.5-9b",
            required=required,
        )
    if entry.backend != "local":
        key_env = entry.api_key_env or {
            "openrouter": "OPENROUTER_API_KEY",
            "nvidia": "NVIDIA_API_KEY",
            "ollama-cloud": "OLLAMA_API_KEY",
        }.get(entry.backend)
        if key_env and not os.environ.get(key_env):
            return CheckResult(
                "model",
                False,
                f"{entry.name} ({entry.tag}) needs {key_env}",
                fix=f"export {key_env}=<your-key>",
                required=required,
            )
        return CheckResult("model", True, f"{entry.name} ({entry.tag}, {entry.backend})", required=required)

    if not ollama_ok:
        return CheckResult(
            "model",
            False,
            f"{entry.tag} (cannot check until Ollama is running)",
            fix=f"open -a Ollama && ollama pull {entry.tag}",
            required=required,
        )
    if entry.tag in digests or (entry.tag + ":latest") in digests:
        return CheckResult("model", True, f"{entry.tag} downloaded", required=required)
    return CheckResult(
        "model",
        False,
        f"{entry.tag} not downloaded",
        fix=f"ollama pull {entry.tag}",
        required=required,
    )


def check_agent(harness_name: str, *, required: bool = True) -> CheckResult:
    found = harnesses.resolve_for_harness(harness_name)
    if found:
        return CheckResult("agent", True, f"{harness_name} ({found})", required=required)
    fix = HARNESS_FIX_COMMANDS.get(
        harness_name, f"install {harness_name} and ensure it is on PATH"
    )
    return CheckResult(
        "agent",
        False,
        f"{harness_name} not found",
        fix=fix,
        required=required,
    )


def check_pytest(*, required: bool = False) -> CheckResult:
    interpreter = grading.pytest_interpreter()
    if interpreter:
        return CheckResult("test tool", True, f"pytest ({interpreter})", required=required)
    return CheckResult(
        "test tool",
        False,
        "pytest not installed (needed for write_tests)",
        fix="uv sync --inexact --extra test",
        required=required,
    )


def check_browser(*, required: bool = False) -> CheckResult:
    probe_script = (
        "from pathlib import Path\n"
        "from playwright.sync_api import sync_playwright\n"
        "with sync_playwright() as p:\n"
        "    path = Path(p.chromium.executable_path)\n"
        "    print(path)\n"
        "    raise SystemExit(0 if path.is_file() else 2)\n"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", probe_script],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return CheckResult(
            "browser",
            False,
            f"playwright check failed ({exc})",
            fix="uv sync --inexact --extra browser && uv run playwright install chromium",
            required=required,
        )
    if proc.returncode == 0:
        exe = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else "chromium"
        return CheckResult("browser", True, f"chromium ({exe})", required=required)
    if proc.returncode == 2:
        return CheckResult(
            "browser",
            False,
            "playwright installed, chromium binary missing",
            fix="uv run playwright install chromium",
            required=required,
        )
    return CheckResult(
        "browser",
        False,
        "playwright not installed (needed for browser-graded packs)",
        fix="uv sync --inexact --extra browser && uv run playwright install chromium",
        required=required,
    )


def run_checks(
    *,
    models_toml: Path,
    model_name: str | None = None,
    harness_name: str = DEFAULT_HARNESS,
    pack_id: str | None = None,
    upstream: str = DEFAULT_UPSTREAM,
    tasks_dir: Path | None = None,
) -> list[CheckResult]:
    """Run all six readiness checks (Python, Ollama, model, agent, test tool, browser)."""
    registry = config.load_effective_models(models_toml, settings.load_settings().models)
    if model_name is None:
        model_name = DEFAULT_MODEL if DEFAULT_MODEL in registry else next(iter(registry), None)
    entry = registry.get(model_name) if model_name else None

    needs_pytest = False
    needs_browser = False
    if pack_id is not None:
        needs_browser = pack_id in BROWSER_PACKS
        if pack_id == "coding-python":
            needs_pytest = True
        elif tasks_dir is not None and (tasks_dir / pack_id.replace("-", "_") / "write_tests").is_dir():
            needs_pytest = True

    py_res = check_python(required=True)
    if entry is None or entry.backend == "local":
        ollama_upstream = (entry.upstream if entry and entry.upstream else upstream)
        ollama_res, digests = check_ollama(ollama_upstream, required=True)
        model_res = check_model(
            entry,
            ollama_ok=ollama_res.ok,
            digests=digests,
            required=True,
            label=model_name,
        )
    else:
        ollama_res, _digests = check_ollama(upstream, required=False)
        model_res = check_model(
            entry,
            ollama_ok=ollama_res.ok,
            digests={},
            required=True,
            label=model_name,
        )
    agent_res = check_agent(harness_name, required=True)
    pytest_res = check_pytest(required=needs_pytest)
    browser_res = check_browser(required=needs_browser)
    return [py_res, ollama_res, model_res, agent_res, pytest_res, browser_res]


def check_for_run(
    *,
    models: list[config.ModelEntry],
    harnesses_requested: list[str],
    pack_id: str,
    task_ids: list[str],
    default_upstream: str,
) -> list[CheckResult]:
    """Return failing CheckResults for what this specific `run` needs."""
    failures: list[CheckResult] = []

    py_res = check_python(required=True)
    if not py_res.ok:
        failures.append(py_res)

    checked_upstreams: dict[str, tuple[CheckResult, dict[str, str]]] = {}
    for entry in models:
        if entry.backend == "local":
            upstream = entry.upstream or default_upstream
            if upstream not in checked_upstreams:
                res, digests = check_ollama(upstream, required=True)
                checked_upstreams[upstream] = (res, digests)
                if not res.ok:
                    failures.append(res)
            ollama_res, digests = checked_upstreams[upstream]
            if ollama_res.ok:
                model_res = check_model(entry, ollama_ok=True, digests=digests, required=True)
                if not model_res.ok:
                    failures.append(model_res)

    for harness_name in harnesses_requested:
        agent_res = check_agent(harness_name, required=True)
        if not agent_res.ok:
            failures.append(agent_res)

    if "write_tests" in task_ids:
        pytest_res = check_pytest(required=True)
        if not pytest_res.ok:
            failures.append(pytest_res)

    if pack_id in BROWSER_PACKS:
        browser_res = check_browser(required=True)
        if not browser_res.ok:
            failures.append(browser_res)

    return failures


def format_checks(results: list[CheckResult]) -> str:
    """Format check results as one line per item."""
    lines = []
    for r in results:
        status = "ok" if r.ok else "missing"
        line = f"{status:<8} {r.name:<10} {r.detail}"
        if not r.ok and r.fix:
            line += f"  fix: {r.fix}"
        lines.append(line)
    return "\n".join(lines)
