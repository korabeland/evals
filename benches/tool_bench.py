"""Tool-reasoning bench (R7): does the model return a correct, well-formed
tool call without anything being executed? This is the sub-15B floor gate
from the origin doc's Success Criteria — a model that can't manage this
shouldn't be trusted on a real repo.

Design note (review finding, binding): the tool schema is embedded IN THE
PROMPT TEXT as a JSON block, and the model is asked to reply with a JSON
object — deliberately NOT passed via the API's `tools` parameter. Small
local models frequently have no tool-call chat template; sending `tools` to
one of those either gets silently ignored or, on some Ollama/model
combinations, produces a 400 before any content comes back at all. Prompting
in plain text means every model produces SOME gradable text response (even
if that response is "I can't help with that" or malformed JSON), which is
what the bench needs to grade a genuine capability floor rather than an API
compatibility quirk.

check_response()'s fenced-JSON decision is pinned by the tests: a JSON tool
call wrapped in ``` or ```json fences is ACCEPTED. The capability being
probed is whether the model can construct a correct tool call, not whether
it can follow "no markdown" formatting instructions exactly — many small
models default to fencing code/JSON regardless of instructions, and
penalizing that would conflate two different skills.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone

import resultslog

DEFAULT_UPSTREAM = "http://127.0.0.1:11434"
POST_TIMEOUT_S = 120.0

# Five original items (not ported from the reference repo — see project
# license note), spanning single- to multi-arg tool calls and including at
# least one enum-typed argument, per the plan's calibration requirement.
TOOL_ITEMS = [
    {
        "id": "weather_lookup",
        "tool": {
            "name": "get_weather",
            "description": "Look up the current weather for a city.",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string", "description": "City name."},
                    "unit": {
                        "type": "string",
                        "enum": ["celsius", "fahrenheit"],
                        "description": "Temperature unit.",
                    },
                },
                "required": ["city", "unit"],
            },
        },
        "user_request": "What's the weather in Tokyo? Give it to me in Celsius.",
        "expected": {
            "name": "get_weather",
            "arguments": {"city": "Tokyo", "unit": "celsius"},
        },
    },
    {
        "id": "file_search",
        "tool": {
            "name": "search_files",
            "description": "Search the filesystem for files matching a glob pattern.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Glob pattern."},
                    "max_results": {
                        "type": "integer",
                        "description": "Maximum number of results to return.",
                    },
                },
                "required": ["pattern", "max_results"],
            },
        },
        "user_request": (
            "Find files matching '*.py' in the project, but only show me "
            "the first 10 results."
        ),
        "expected": {
            "name": "search_files",
            "arguments": {"pattern": "*.py", "max_results": 10},
        },
    },
    {
        "id": "unit_convert",
        "tool": {
            "name": "convert_units",
            "description": "Convert a numeric value from one unit to another.",
            "parameters": {
                "type": "object",
                "properties": {
                    "value": {"type": "number", "description": "Value to convert."},
                    "from_unit": {"type": "string", "description": "Source unit."},
                    "to_unit": {"type": "string", "description": "Target unit."},
                },
                "required": ["value", "from_unit", "to_unit"],
            },
        },
        "user_request": "Convert 5 miles to kilometers.",
        "expected": {
            "name": "convert_units",
            "arguments": {"value": 5, "from_unit": "miles", "to_unit": "kilometers"},
        },
    },
    {
        "id": "calendar_add",
        "tool": {
            "name": "add_calendar_event",
            "description": "Add an event to the calendar.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Event title."},
                    "date": {
                        "type": "string",
                        "description": "Event date, YYYY-MM-DD.",
                    },
                    "duration_minutes": {
                        "type": "integer",
                        "description": "Event length in minutes.",
                    },
                },
                "required": ["title", "date", "duration_minutes"],
            },
        },
        "user_request": (
            "Add a calendar event called 'Team Sync' on 2026-08-01 for 30 minutes."
        ),
        "expected": {
            "name": "add_calendar_event",
            "arguments": {
                "title": "Team Sync",
                "date": "2026-08-01",
                "duration_minutes": 30,
            },
        },
    },
    {
        "id": "reminder_priority",
        "tool": {
            "name": "create_reminder",
            "description": "Create a reminder with a priority level.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Reminder text."},
                    "priority": {
                        "type": "string",
                        "enum": ["low", "medium", "high"],
                        "description": "How urgent the reminder is.",
                    },
                },
                "required": ["text", "priority"],
            },
        },
        "user_request": "Remind me to buy milk, and mark it high priority.",
        "expected": {
            "name": "create_reminder",
            "arguments": {"text": "buy milk", "priority": "high"},
        },
    },
]

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def _build_prompt(item: dict) -> str:
    schema_json = json.dumps(item["tool"], indent=2)
    return (
        "You have exactly one tool available, described below as a JSON schema:\n\n"
        f"```json\n{schema_json}\n```\n\n"
        f"User request: {item['user_request']}\n\n"
        "Reply with ONLY a single JSON object of the form "
        '{"name": <tool name>, "arguments": {<argument name>: <value>, ...}} '
        "that calls the single appropriate tool for this request. "
        "Do not include any other text, explanation, or markdown formatting — "
        "just the JSON object."
    )


def _extract_json_text(text: str) -> str | None:
    """Return the substring to attempt JSON-parsing, or None if there's no
    plausible JSON object in `text`.

    Unwraps the first ``` or ```json fenced block if present (the pinned
    accept-fences decision), then finds the first balanced {...} span by
    depth-counting braces — so trailing prose after a valid JSON object
    (or preceding prose before one) doesn't break parsing.
    """
    fence_match = _FENCE_RE.search(text)
    candidate = fence_match.group(1) if fence_match else text

    start = candidate.find("{")
    if start == -1:
        return None
    depth = 0
    for i in range(start, len(candidate)):
        ch = candidate[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return candidate[start : i + 1]
    return None  # unbalanced braces — no complete object found


def check_response(text: str, expected: dict) -> tuple[bool, str]:
    """Grade one model response against the expected {name, arguments} call.

    Requires an exact name match and an exact key/value match on arguments
    (dict equality — Python's `==` already treats 5 == 5.0, so no separate
    numeric-coercion logic is needed). Anything else — no JSON, malformed
    JSON, wrong tool, or an arguments mismatch — is a fail with a short
    reason for `notes`.
    """
    snippet = _extract_json_text(text or "")
    if snippet is None:
        return False, "no JSON object found in response"

    try:
        obj = json.loads(snippet)
    except json.JSONDecodeError as e:
        return False, f"malformed JSON: {e}"

    if not isinstance(obj, dict):
        return False, "response JSON is not an object"

    name = obj.get("name")
    if name != expected["name"]:
        return False, f"wrong tool: got {name!r}, expected {expected['name']!r}"

    args = obj.get("arguments")
    if not isinstance(args, dict):
        return False, "missing or non-object 'arguments'"

    if args != expected["arguments"]:
        exp_args = expected["arguments"]
        missing = sorted(set(exp_args) - set(args))
        extra = sorted(set(args) - set(exp_args))
        mismatched = sorted(
            k for k in set(args) & set(exp_args) if args[k] != exp_args[k]
        )
        detail = []
        if missing:
            detail.append(f"missing args {missing}")
        if extra:
            detail.append(f"extra args {extra}")
        if mismatched:
            detail.append(f"wrong values for {mismatched}")
        return False, "argument mismatch: " + "; ".join(detail)

    return True, "ok"


def _post_json(url: str, payload: dict) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=POST_TIMEOUT_S) as resp:
        return json.load(resp)


def _token_fields(resp: dict) -> dict:
    """Native /api/chat also returns prompt_eval_count/eval_count on a
    non-streaming response; capture them when present, blank otherwise."""
    fields: dict = {}
    prompt_count = resp.get("prompt_eval_count")
    eval_count = resp.get("eval_count")
    if prompt_count is not None:
        fields["prompt_tokens"] = prompt_count
    if eval_count is not None:
        fields["completion_tokens"] = eval_count
    if prompt_count is not None and eval_count is not None:
        fields["total_tokens"] = prompt_count + eval_count
    total_duration_ns = resp.get("total_duration")
    if total_duration_ns:
        fields["wall_time_s"] = round(total_duration_ns / 1e9, 3)
    return fields


def _base_row(entry, run_id: str, commit: str, condition: str) -> dict:
    return {
        "run_id": run_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model_tag": entry.tag,
        "backend_type": "local" if entry.backend == "local" else "cloud",
        "backend_name": entry.backend,
        "harness": "direct",
        "task_pack": "benches",
        "task_pack_version": "1",
        "task": "tool",
        "repetition_index": 0,
        "context_length": entry.context_length,
        "temperature": entry.temperature,
        "thinking": entry.thinking,
        "suite_commit": commit,
        "condition": condition,
    }


def run(entry, results_path, upstream: str = DEFAULT_UPSTREAM) -> int:
    """Run the tool-reasoning bench for one model across TOOL_ITEMS.

    One row per item. A transport exception for one item becomes an error
    row for that item only; the loop still tries every remaining item.
    """
    run_id = resultslog.new_run_id()
    commit = resultslog.suite_commit()

    for item in TOOL_ITEMS:
        row = _base_row(entry, run_id, commit, condition=f"item={item['id']}")
        try:
            payload = {
                "model": entry.tag,
                "messages": [{"role": "user", "content": _build_prompt(item)}],
                "stream": False,
                "options": {"temperature": 0},
            }
            resp = _post_json(upstream + "/api/chat", payload)
            text = resp.get("message", {}).get("content", "")
            row.update(_token_fields(resp))

            ok, reason = check_response(text, item["expected"])
            if ok:
                row["status"] = "pass"
                row["failure_reason"] = ""
            else:
                row["status"] = "fail"
                row["failure_reason"] = "wrong_answer"
                row["notes"] = reason
        except (urllib.error.URLError, OSError, ValueError) as exc:
            row["status"] = "error"
            row["failure_reason"] = (str(exc) or type(exc).__name__)[:300]
        resultslog.append(results_path, row)

    return 0
