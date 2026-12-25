"""Claude Code adapter: headless invocation via ANTHROPIC_* env vars, pointed
at the logging proxy's /v1/messages endpoint.

Claude Code speaks the Anthropic Messages API natively, so redirecting it at
the proxy is a matter of env vars — no config file, no provider-entry
bookkeeping like Pi needs. ANTHROPIC_BASE_URL takes the bare proxy_url
(Claude Code appends /v1/messages itself); ANTHROPIC_AUTH_TOKEN is a dummy
value the local daemon ignores, set only because Claude Code refuses to start
without some credential present.

argv: --allowedTools grants the tool surface the other harnesses get
from their own auto-approve flags (Write, Edit, Read, Bash, Glob, Grep),
without reaching for a blanket permission bypass. --strict-mcp-config with
no --mcp-config given means zero MCP servers load — an eval cell should only
exercise the model's own tool use, not whatever MCP servers happen to be
configured on this machine.

Env scrubbing (correctness-critical, not hygiene): if a real
ANTHROPIC_API_KEY leaked into the child environment, Claude Code would
authenticate against the hosted Anthropic API instead of the local proxy —
the run would silently benchmark a frontier model instead of the local one,
writing a completely false row into the append-only results log. So
ANTHROPIC_API_KEY is removed, not just overridden alongside it; the same
goes for CLAUDE_CODE_USE_BEDROCK/CLAUDE_CODE_USE_VERTEX, which would
redirect Claude Code at a different hosted backend entirely.

CLAUDE_CONFIG_DIR isolation: without it, Claude Code loads the user's global
~/.claude config (personal CLAUDE.md instructions, MCP servers), which
measured 38,168 input tokens on a trivial prompt versus 23,167 when isolated
(verified live) — that ~15k of user-specific context is prompt shaping the
other three harnesses never receive, and would break cross-harness
comparability. prepare() creates one stable scratch config dir under the
system temp dir (never the user's home, never a fresh dir per run) and
reuses it for the rest of the process, deduped the same way Pi's models.json
setup is (an _ensured set keyed by "already done" rather than by tag, since
there's nothing per-model to isolate here).
"""

from __future__ import annotations

import functools
import os
import tempfile
from pathlib import Path

from harnesses import resolve_binary, run_version_command

BINARY = str(Path("~/.local/bin/claude").expanduser())
PATH_NAME = "claude"

# One stable scratch config dir for the whole process, under the system temp
# dir — never the user's home, never rebuilt per run (see module docstring).
CLAUDE_CONFIG_DIR = Path(tempfile.gettempdir()) / "eval-suite-claude-code-config"

# Claude Code ignores TMPDIR and makes its own folder under /private/tmp,
# which the eval sandbox refuses, so its shell tool could not start. The runner
# points these variables at the run's temp folder, as it does TMPDIR.
TEMP_DIR_ENV_VARS = ("CLAUDE_CODE_TMPDIR",)

# Env vars whose presence would redirect Claude Code at a hosted backend
# instead of the local proxy (see module docstring's scrubbing rationale).
_SCRUBBED_ENV_VARS = (
    "ANTHROPIC_API_KEY",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
)

# Set once prepare() has made sure CLAUDE_CONFIG_DIR exists, so repeat cells
# in the same sweep skip the mkdir.
_ensured: set[str] = set()


def prepare(entry, proxy_url: str) -> None:
    """The optional adapter prepare hook (see harnesses/__init__ contract):
    make sure the isolated CLAUDE_CONFIG_DIR exists before Claude Code's
    first run of a sweep. Deduped so repeat cells skip the mkdir."""
    if "config-dir" in _ensured:
        return
    CLAUDE_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    _ensured.add("config-dir")


def command(prompt_text: str, model_entry, proxy_url: str) -> tuple[list[str], dict]:
    """Headless Claude Code invocation:
    `claude -p PROMPT --allowedTools ... --strict-mcp-config`.

    The proxy redirection happens entirely through the ANTHROPIC_* env vars
    overlaid on os.environ; a real ANTHROPIC_API_KEY (and the Bedrock/Vertex
    backend switches) are scrubbed rather than merely overridden, since their
    mere presence — not just being unused — would let Claude Code authenticate
    against a hosted backend (see module docstring).
    """
    argv = [
        resolve_binary("claude-code", BINARY, PATH_NAME),
        "-p", prompt_text,
        "--allowedTools", "Write,Edit,Read,Bash,Glob,Grep",
        "--strict-mcp-config",
    ]
    env = dict(os.environ)
    for key in _SCRUBBED_ENV_VARS:
        env.pop(key, None)
    env["ANTHROPIC_BASE_URL"] = proxy_url
    env["ANTHROPIC_AUTH_TOKEN"] = "ollama"
    env["ANTHROPIC_MODEL"] = model_entry.tag
    env["CLAUDE_CONFIG_DIR"] = str(CLAUDE_CONFIG_DIR)
    return argv, env


@functools.cache
def version() -> str:
    return run_version_command([resolve_binary("claude-code", BINARY, PATH_NAME), "--version"])
