"""The harness adapter contract, as plain module functions.

An adapter is a module (harnesses/pi.py, harnesses/qwen_code.py, ...) that
turns "run this prompt with this model through this proxy" into a subprocess
invocation. Each adapter module exposes:

    command(prompt_text, model_entry, proxy_url) -> (argv, env)
        argv is the full command line to exec; env is the FULL environment
        for the subprocess (an overlay on os.environ, never a partial dict —
        harnesses need PATH, HOME, etc. to function). All harness-specific
        shaping (flags, env vars, config-file entries) lives here and only
        here, so the task-packs stay harness-neutral.

    version() -> str
        The harness binary's --version output, stripped, or "" if the binary
        is missing/broken. Cached per process (a sweep asks once, not per
        cell). This feeds the results log's harness_version column, which
        exists to disambiguate March-vs-June comparisons — so it shells out
        to the real binary rather than hardcoding anything.

    optional `prepare(entry, proxy_url)` — one-time per-sweep setup a harness
        needs before its first run (only Pi defines it today: its models.json
        provider entry). The runner calls it duck-typed via getattr, so
        adapters without the hook need no stub.

    optional `TEMP_DIR_ENV_VARS` — variables, besides TMPDIR/TEMP/TMP, that
        a harness reads for its temp folder. The runner points them at the
        run's own temp folder, the only one the sandbox lets it write.

The runner owns everything else: subprocess execution, cwd=workspace, output
capture, timeout, and kill. Adapters never spawn anything themselves.
"""

from __future__ import annotations

import importlib
import os
import shutil
import subprocess
from pathlib import Path

from config import HARNESSES


def _is_executable_file(path: str | Path) -> bool:
    candidate = Path(path)
    return candidate.is_file() and os.access(candidate, os.X_OK)


def find_binary(
    name: str, default_binary: str, path_name: str | None = None
) -> str | None:
    """Locate a harness executable: settings override, present folder, then PATH."""
    import settings

    override = settings.load_settings().programs.get(name)
    if override:
        return override if _is_executable_file(override) else None
    if _is_executable_file(default_binary):
        return default_binary
    if path_name:
        found = shutil.which(path_name)
        if found:
            return found
    return None


def resolve_binary(
    name: str, default_binary: str, path_name: str | None = None
) -> str:
    """Like find_binary, but returns the settings override or default_binary when missing."""
    import settings

    override = settings.load_settings().programs.get(name)
    if override:
        return override
    if _is_executable_file(default_binary):
        return default_binary
    if path_name:
        found = shutil.which(path_name)
        if found:
            return found
    return default_binary


def resolve_for_harness(name: str) -> str | None:
    """Return the executable path for a registered harness, or None if missing."""
    adapter = get_adapter(name)
    default_binary = getattr(adapter, "BINARY", None)
    if not default_binary:
        return None
    path_name = getattr(adapter, "PATH_NAME", None)
    return find_binary(name, default_binary, path_name)


def get_adapter(name: str):
    """Resolve a harness name to its adapter module via config.HARNESSES.

    Import happens on demand, so naming a harness in the registry before its
    adapter module exists (U7) is fine as long as nobody selects it.
    """
    try:
        module_path = HARNESSES[name]
    except KeyError:
        raise KeyError(
            f"unknown harness {name!r}; valid harnesses: {', '.join(sorted(HARNESSES))}"
        ) from None
    return importlib.import_module(module_path)


def run_version_command(argv: list[str]) -> str:
    """Shared helper for adapters' version(): run `binary --version`, 10s cap.

    Returns the stripped stdout (or stderr, for binaries that print their
    version there), or "" on any failure — a missing binary shouldn't ever
    be the thing that kills a sweep; the run itself will surface that as a
    proper error row.
    """
    try:
        result = subprocess.run(
            argv, capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip() or result.stderr.strip()
