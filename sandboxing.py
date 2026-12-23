"""Build the macOS write boundary for a single harness process."""

from __future__ import annotations

import json
from pathlib import Path


SANDBOX_EXEC = "/usr/bin/sandbox-exec"


def _harness_state_paths(harness_name: str | None, env: dict[str, str]) -> list[Path]:
    """Return only the configuration and state locations a harness uses."""
    paths = []
    env_paths = {
        "pi": ("PI_CODING_AGENT_DIR",),
        "claude-code": ("CLAUDE_CONFIG_DIR",),
        "opencode": (
            "HOME",
            "XDG_CONFIG_HOME",
            "XDG_DATA_HOME",
            "XDG_CACHE_HOME",
            "XDG_STATE_HOME",
        ),
        "mini-swe-agent": ("MSWEA_GLOBAL_CONFIG_DIR",),
    }
    for key in env_paths.get(harness_name, ()):
        value = env.get(key)
        if value:
            paths.append(Path(value))

    home = Path(env.get("HOME", str(Path.home())))
    if harness_name == "qwen-code":
        paths.append(home / ".qwen")
    elif harness_name == "goose":
        paths.extend(
            [
                home / ".config" / "goose",
                home / ".local" / "share" / "goose",
                home / ".cache" / "goose",
            ]
        )
    return paths


def profile(
    workspace: str | Path, env: dict[str, str], harness_name: str | None = None
) -> str:
    """Allow reads and network; permit writes only to approved roots.

    Pi runs may also write data to /dev/null.
    """
    roots = [Path(workspace)]
    roots.extend(_harness_state_paths(harness_name, env))
    unique_roots = sorted({path.resolve() for path in roots}, key=str)
    rules = [
        "(version 1)",
        "(allow default)",
        '(deny file-write* (subpath "/"))',
    ]
    rules.extend(
        f"(allow file-write* (subpath {json.dumps(str(path))}))"
        for path in unique_roots
    )
    if harness_name == "pi":
        # file-write-data alone covers redirects and leaves the device's
        # metadata and every other /dev node refused.
        rules.append('(allow file-write-data (literal "/dev/null"))')
    return "\n".join(rules)


def command(
    argv: list[str],
    env: dict[str, str],
    workspace: str | Path,
    harness_name: str | None = None,
) -> list[str]:
    """Prefix a harness command with the built-in macOS sandbox."""
    return [SANDBOX_EXEC, "-p", profile(workspace, env, harness_name), *argv]
