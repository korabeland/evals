"""Direct Ollama runner for the fixed IFBench and Natural Plan samples."""

from __future__ import annotations

import json
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import config
import jobnames
import ollamaapi
import request_settings
import resultslog
import settings
from benches import DEFAULT_UPSTREAM
from answer_packs import PACKS
from answer_packs.grading import ifbench_grade, natural_plan_grade

ROOT = Path(__file__).resolve().parents[1]


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def grade(pack: str, expected: dict, response: str) -> dict | bool:
    if pack == "ifbench":
        return ifbench_grade(expected, response)
    return natural_plan_grade(expected, response)


def _response(
    entry: config.ModelEntry, prompt: str, think: bool | str | None
) -> tuple[str, float, int | None, int | None]:
    payload = {
        "model": entry.tag,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "options": {
            "temperature": 0,
            **({"num_predict": entry.max_tokens} if entry.max_tokens is not None else {}),
        },
        **({"think": think} if think is not None else {}),
    }
    started = time.monotonic()
    result = ollamaapi.post_json_direct(f"{DEFAULT_UPSTREAM}/api/chat", payload, timeout=600)
    elapsed = time.monotonic() - started
    content = result.get("message", {}).get("content")
    if not isinstance(content, str):
        raise ValueError("Ollama returned no message content")
    return content, elapsed, result.get("prompt_eval_count"), result.get("eval_count")


@jobnames.for_pack
def run(model: str, pack: str, thinking: str | None = None) -> int:
    version, folder, results_name = PACKS[pack]
    pack_path = ROOT / "tasks" / folder
    cases = _jsonl(pack_path / "data" / "cases.jsonl")
    expected_rows = _jsonl(pack_path / "data" / "answers.jsonl")
    expected = {row["id"]: row for row in expected_rows}
    if len(cases) != len(expected) or any(case["id"] not in expected for case in cases):
        print(f"error: {pack} case and answer files do not match", file=sys.stderr)
        return 1
    try:
        entry = config.load_effective_models(ROOT / "models.toml", settings.load_settings().models)[model]
    except (config.ConfigError, KeyError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if entry.backend != "local":
        print("error: answer packs require a local Ollama model", file=sys.stderr)
        return 1
    level = entry.thinking if thinking is None else thinking
    think = None
    if level is not None:
        try:
            info = ollamaapi.post_json_direct(
                f"{DEFAULT_UPSTREAM}/api/show", {"model": entry.tag}, timeout=10
            )
        except (OSError, ValueError) as error:
            print(f"error: {entry.tag}: cannot confirm thinking level {level!r}: {error}", file=sys.stderr)
            return 1
        think = request_settings.resolve_thinking(info, level)
        if think is None:
            print(f"error: {entry.tag}: unsupported thinking setting {level!r}", file=sys.stderr)
            return 1
    applied = {} if think is None else {"thinking": think}
    try:
        catalog = ollamaapi.fetch_json_direct(
            f"{DEFAULT_UPSTREAM}/api/tags", timeout=3
        )
        digests = ollamaapi.digest_map(catalog)
    except Exception:
        digests = {}
    model_digest = ollamaapi.lookup_digest(digests, entry.tag)
    if pack == "ifbench":
        import nltk
        required = (
            "tokenizers/punkt_tab/english/",
            "corpora/stopwords",
            "taggers/averaged_perceptron_tagger_eng/",
        )
        try:
            for resource in required:
                nltk.data.find(resource)
        except LookupError:
            print("error: IFBench local NLTK resources are missing; see tasks/ifbench/README.md", file=sys.stderr)
            return 1
    output = ROOT / f"results-{results_name}.csv"
    run_id = resultslog.new_run_id()
    commit = resultslog.suite_commit()
    constraint_total = strict_pass = loose_pass = 0
    strict_prompt_pass = loose_prompt_pass = 0
    constraint_success: dict[str, list[int]] = {}
    errors = 0
    for index, case in enumerate(cases, 1):
        row = {
            "run_id": run_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "model_tag": entry.tag,
            "model_digest": model_digest,
            "backend_type": entry.backend_type,
            "backend_name": entry.backend,
            "harness": "direct",
            "task_pack": pack,
            "task_pack_version": version,
            "task": case["id"],
            "repetition_index": 0,
            "context_length": "",
            "temperature": 0,
            "thinking": "" if think is None else think,
            "sampling_params": json.dumps(
                {
                    "effective": {
                        "temperature": 0,
                        "max_tokens": entry.max_tokens,
                        **applied,
                    }
                },
                sort_keys=True,
            ),
            "suite_commit": commit,
            "condition": "sampled-answer-task",
        }
        try:
            response, elapsed, prompt_tokens, completion_tokens = _response(entry, case["prompt"], think)
            row.update({"wall_time_s": round(elapsed, 3), "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens})
            # Set before grading, so a surprising or failed grade can still be read.
            row["notes"] = json.dumps({"response": response})
            result = grade(pack, expected[case["id"]], response)
            if pack == "ifbench":
                passed = result["strict_prompt_pass"]
                constraint_total += len(result["strict_constraints"])
                strict_pass += sum(result["strict_constraints"])
                loose_pass += sum(result["loose_constraints"])
                strict_prompt_pass += int(result["strict_prompt_pass"])
                loose_prompt_pass += int(result["loose_prompt_pass"])
                for instruction_id, strict_followed, loose_followed in zip(
                    expected[case["id"]]["instruction_id_list"],
                    result["strict_constraints"],
                    result["loose_constraints"],
                ):
                    totals = constraint_success.setdefault(instruction_id, [0, 0, 0])
                    totals[0] += int(strict_followed)
                    totals[1] += int(loose_followed)
                    totals[2] += 1
                row["notes"] = json.dumps(
                    {**result, "response": response}, separators=(",", ":"), sort_keys=True
                )
            else:
                passed = result
            row["status"] = "pass" if passed else "fail"
            row["failure_reason"] = "" if passed else "wrong_answer"
        except (TimeoutError, socket.timeout):
            row.update({"status": "fail", "failure_reason": "timeout"})
        except (OSError, ValueError, config.ConfigError) as error:
            errors += 1
            row.update({"status": "error", "failure_reason": str(error)[:300]})
        resultslog.append(output, row)
        print(f"{index}/{len(cases)} {case['id']} {row['status']}", flush=True)
    print(f"pack={pack} version={version} model={entry.name} results={output}")
    if pack == "ifbench":
        prompts = len(cases) - errors
        print(f"strict prompt pass: {strict_prompt_pass}/{prompts}")
        print(f"loose prompt pass: {loose_prompt_pass}/{prompts}")
        print(f"strict constraint success: {strict_pass}/{constraint_total}")
        print(f"loose constraint success: {loose_pass}/{constraint_total}")
        for instruction_id in sorted(constraint_success):
            strict_successes, loose_successes, count = constraint_success[instruction_id]
            print(
                f"{instruction_id} strict {strict_successes}/{count} "
                f"loose {loose_successes}/{count}"
            )
    return 1 if errors else 0
