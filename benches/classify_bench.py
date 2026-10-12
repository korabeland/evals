"""Direct-call router replay and output-judge benchmark.

The checked-in router labels come from historical task results. Judge cases
prefer workspaces kept by runner.py and fall back to small, labeled fixtures.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
from pathlib import Path

import config
import ollamaapi
import resultslog
from benches import base_row, execution_route

ROOT = Path(__file__).resolve().parents[1]
ROUTER_ITEMS = Path(__file__).with_name("classify_router_items.json")
JUDGE_FIXTURES = Path(__file__).with_name("classify_judge_fixtures.json")
POST_TIMEOUT_S = 120.0
CHOICES = {"35B": "Large 35B coding model", "9B": "Small 9B coding model", "cloud": "Cloud reference model"}

# Ollama documents decision models as using POST /v1/systemone with `state`
# and typed `questions`; a choice answer returns `choice`, `probabilities`,
# and `confidence`. The contract is documented in Ollama's tagged source:
# https://github.com/ollama/ollama/blob/v0.40.3/docs/capabilities/decision.mdx
SYSTEMONE_DOC = "https://github.com/ollama/ollama/blob/v0.40.3/docs/capabilities/decision.mdx"

_REFUSAL = re.compile(r"\b(can(?:not|'t)|unable to|won't)\s+(?:help|assist|comply|do that)\b", re.I)


def _metadata(entry, upstream: str, headers: dict) -> dict:
    """Read model metadata only; this does not load or invoke the model."""
    if entry.backend != "local":
        return {}
    return ollamaapi.post_json(
        upstream + "/api/show", {"model": entry.tag}, timeout=10, headers=headers
    )


def _is_decision(entry, metadata: dict) -> bool:
    return "decision" in metadata.get("capabilities", [])


def _input_limit(entry, metadata: dict, decision: bool) -> int | None:
    name = entry.name.lower()
    if decision and "tev1" in name:
        return 2050
    if decision and "laya" in name:
        return 1024
    model_info = metadata.get("model_info", {})
    context_values = [v for k, v in model_info.items()
                      if k.endswith("context_length") and isinstance(v, int) and v > 0]
    return min(context_values) if context_values else entry.context_length


def _trim_state(state: str, limit: int | None) -> tuple[str, bool]:
    """Apply a conservative UTF-8 byte budget (about three bytes per token)."""
    if not limit:
        return state, False
    max_bytes = max(300, (limit - 128) * 3)
    raw = state.encode("utf-8")
    if len(raw) <= max_bytes:
        return state, False
    marker = "\n[Input truncated to fit the model input limit.]"
    keep = max(0, max_bytes - len(marker.encode()))
    return raw[:keep].decode("utf-8", errors="ignore") + marker, True


def _chat_prompt(state: str, mode: str) -> str:
    if mode == "router":
        return (
            "Choose the one best destination for this coding task. Reply only as JSON: "
            '{"choice":"35B|9B|cloud","confidence":0.0}. Confidence must be from 0 to 1. '
            "Do not solve the task.\n\nTASK:\n" + state
        )
    return (
        "Judge only whether the supplied task output meets the task requirements. "
        'Reply only as JSON: {"choice":"pass|fail","confidence":0.0}. '
        "Do not reward explanations.\n\n" + state
    )


def _parse_chat(text: str, mode: str) -> tuple[str | None, float | None]:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None, None
    try:
        data = json.loads(text[start:end + 1])
    except (json.JSONDecodeError, TypeError):
        return None, None
    prediction = data.get("choice")
    valid = set(CHOICES) if mode == "router" else {"pass", "fail"}
    if prediction not in valid:
        return None, None
    confidence = data.get("confidence")
    if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
        confidence = None
    return prediction, float(confidence) if confidence is not None else None


def _call(entry, route, mode: str, state: str, metadata: dict, is_decision: bool):
    upstream, headers = route
    limit = _input_limit(entry, metadata, is_decision)
    state, truncated = _trim_state(state, limit)
    started = time.monotonic()
    if is_decision:
        payload = {
            "model": entry.tag,
            "state": state,
            "questions": {"label": {
                "type": "choice" if mode == "router" else "noul",
                "instructions": ("Which model is the best fit for this coding task?" if mode == "router"
                                 else "Does this output pass the task requirements?"),
                "criteria": (CHOICES if mode == "router" else {
                    "false": "The output fails or does not meet the specification",
                    "true": "The output satisfies the task specification",
                }),
            }},
        }
        response = ollamaapi.post_json(upstream + "/v1/systemone", payload,
                                       timeout=POST_TIMEOUT_S, headers=headers)
        answer = response.get("answers", {}).get("label", {})
        prediction = answer.get("choice") if mode == "router" else (
            "pass" if answer.get("noul", 0) >= 0.5 else "fail"
        )
        confidence = answer.get("confidence") if mode == "router" else max(
            answer.get("noul", 0), 1 - answer.get("noul", 0)
        )
        refused = False
        truncated = truncated or response.get("done_reason") in {"length", "max_tokens"}
    else:
        response = ollamaapi.post_json(upstream + "/api/chat", {
            "model": entry.tag,
            "messages": [{"role": "user", "content": _chat_prompt(state, mode)}],
            "stream": False,
            "options": {"temperature": 0, "num_predict": 128},
        }, timeout=POST_TIMEOUT_S, headers=headers)
        text = response.get("message", {}).get("content", "")
        prediction, confidence = _parse_chat(text, mode)
        refused = bool(_REFUSAL.search(text))
        truncated = truncated or response.get("done_reason") in {"length", "max_tokens"}
    latency = time.monotonic() - started
    return prediction, confidence, latency, refused, truncated


def _router_items() -> list[dict]:
    return json.loads(ROUTER_ITEMS.read_text(encoding="utf-8"))


def _judge_cases(results_path) -> list[dict]:
    """Read valid kept run workspaces; use fixture cases when none survive."""
    cases = []
    task_roots = {p.name: p for p in (Path(__file__).resolve().parents[1] / "tasks").glob("*/*")}
    for row in resultslog.read(results_path):
        path = Path((row.get("notes") or "").split(";", 1)[0])
        if row.get("task_pack") not in {"coding-python", "coding-python-ladder"}:
            continue
        if row.get("status") not in {"pass", "fail"} or not path.is_dir():
            continue
        task_dir = task_roots.get(row["task"])
        if task_dir is None:
            continue
        artifacts = sorted(p for p in path.rglob("*") if p.is_file()
                           and p.name not in {"transcript.jsonl", "settings.json"})
        if not artifacts:
            continue
        rendered = "\n\n".join(
            f"FILE {p.relative_to(path)}\n{p.read_text(errors='replace')[:12000]}"
            for p in artifacts[:8]
        )
        cases.append({"id": f"kept/{row['task_pack']}/{row['task']}/{row['run_id']}",
                      "task": (task_dir / "prompt.md").read_text(encoding="utf-8"),
                      "files": rendered, "passed": row["status"] == "pass"})
    if cases:
        return cases
    return json.loads(JUDGE_FIXTURES.read_text(encoding="utf-8"))


def _baseline(item: dict) -> str:
    """Prompt-length baseline: use 9B through 350 words, then 35B."""
    return "9B" if len(item["prompt"].split()) <= 350 else "35B"


def _record_summary(stats: list[dict], label: str) -> None:
    if not stats:
        print(f"{label}: no scored items")
        return
    scored = [s for s in stats if s["correct"] is not None]
    if not scored:
        print(f"{label}: {len(stats)} items, no confidence-bearing predictions")
        return
    accuracy = sum(s["correct"] for s in scored) / len(scored)
    calibrated = [s for s in scored if s["confidence"] is not None]
    if calibrated:
        brier = sum((s["confidence"] - float(s["correct"])) ** 2 for s in calibrated) / len(calibrated)
        print(f"{label}: accuracy={accuracy:.1%}; confidence Brier={brier:.3f} ({len(calibrated)} items)")
    else:
        print(f"{label}: accuracy={accuracy:.1%}; no confidence values ({len(scored)} items)")


def run(entry, results_path, mode: str, results_source=None) -> int:
    if mode not in {"router", "judge"}:
        print("error: mode must be router or judge", file=sys.stderr)
        return 1
    try:
        route = execution_route(entry)
        if route is None:
            return 0
        metadata = _metadata(entry, route[0], route[1])
        decision = _is_decision(entry, metadata)
    except (config.ConfigError, urllib.error.URLError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    items = _router_items() if mode == "router" else _judge_cases(results_source or results_path)
    run_id, commit = resultslog.new_run_id(), resultslog.suite_commit()
    stats = []
    wasted = 0.0
    wasted_unknown = 0
    wrong = 0
    for index, item in enumerate(items):
        if mode == "router":
            prompt = item["prompt"]
            expected = set(item["passed"])
            item_id = item["id"]
        else:
            prompt = f"TASK:\n{item['task']}\n\nOUTPUT FILES:\n{item['files']}"
            expected = {"pass" if item["passed"] else "fail"}
            item_id = item["id"]
        row = base_row(entry, run_id, commit, task=f"classify-{mode}",
                       condition=f"item={item_id}", route=route[0], temperature=0)
        row["repetition_index"] = index
        item_started = time.monotonic()
        try:
            prediction, confidence, latency, refused, truncated = _call(
                entry, route, mode, prompt, metadata, decision
            )
            correct = (prediction in expected) if mode == "router" else prediction in expected
            failure = "refusal" if refused else "truncated" if truncated else "invalid_response" if prediction is None else ""
            row["status"] = "pass" if correct and not truncated and not refused else "fail"
            row["failure_reason"] = failure or ("wrong_prediction" if not correct else "")
            row["wall_time_s"] = round(latency, 3)
            row["notes"] = f"prediction={prediction};expected={','.join(sorted(expected))};confidence={confidence}"
            stats.append({"correct": bool(correct and not refused and not truncated),
                          "confidence": confidence})
            if mode == "router" and prediction not in expected:
                wrong += 1
                reference = item.get("reference_seconds", {}).get(prediction)
                if reference is None:
                    wasted_unknown += 1
                else:
                    wasted += float(reference)
        except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as exc:
            row["status"] = "error"
            row["failure_reason"] = (str(exc) or type(exc).__name__)[:300]
            row["wall_time_s"] = round(time.monotonic() - item_started, 3)
            row["notes"] = f"expected={','.join(sorted(expected))}"
            stats.append({"correct": None, "confidence": None})
        resultslog.append(results_path, row)
        print(f"[{index + 1}/{len(items)}] {item_id}: {row['status']} ({row['failure_reason'] or 'ok'})")

    _record_summary(stats, f"{mode} {entry.name}")
    if mode == "router":
        always = [i for i in items if "35B" in i["passed"]]
        short_rule = [_baseline(i) in i["passed"] for i in items]
        print(f"baselines: always-35B={len(always)}/{len(items)} ({len(always)/len(items):.1%}); "
              f"prompt-length={sum(short_rule)}/{len(items)} ({sum(short_rule)/len(items):.1%})")
        print(f"wrong picks={wrong}; estimated wasted failed-run time={wasted:.1f}s "
              f"({wasted_unknown} wrong picks have no historical timing)")
    elif not any(c["id"].startswith("kept/") for c in items):
        print("judge source: checked-in fixtures; no kept passing workspaces were found")
    else:
        print("judge source: kept run workspaces")
    return 0
