"""Headless entry point; the agent loop remains mini-swe-agent's own."""
import atexit
import faulthandler
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path


def main():
    tag, proxy, prompt = sys.argv[1:]
    timeout_text = os.environ.get("EVAL_MINI_REQUEST_TIMEOUT_S", "120")
    request_timeout_s = int(timeout_text)
    if request_timeout_s <= 0:
        raise ValueError("EVAL_MINI_REQUEST_TIMEOUT_S must be a positive integer")
    workspace = Path.cwd()
    (workspace / "mini_prompt.txt").write_text(prompt)

    def record(event, **fields):
        with (workspace / "mini_lifecycle.jsonl").open("a") as output:
            output.write(json.dumps({"event": event, "time": time.time(), **fields}) + "\n")

    stacks = (workspace / "mini_stacks.txt").open("a")
    if hasattr(signal, "SIGUSR1"):
        faulthandler.register(signal.SIGUSR1, file=stacks, all_threads=True)

    observed_threads = []

    def exiting():
        for thread in observed_threads:
            if not thread.is_alive():
                record("thread_exit_observed", name=thread.name, ident=thread.ident)
        record("python_exit")
        faulthandler.cancel_dump_traceback_later()
        if hasattr(signal, "SIGUSR1"):
            faulthandler.unregister(signal.SIGUSR1)
        stacks.close()

    atexit.register(exiting)
    record("process_started")
    import litellm
    from minisweagent.agents.default import DefaultAgent
    from minisweagent.environments.local import LocalEnvironment
    from minisweagent.models.litellm_textbased_model import LitellmTextbasedModel

    class RecordedAgent(DefaultAgent):
        def add_messages(self, *messages):
            result = super().add_messages(*messages)
            if any(m.get("extra", {}).get("exit_status") == "Submitted" for m in messages):
                record("submitted")
                # Diagnostic only: captures a lingering thread or shutdown hook
                # without changing the agent deadline or exit status.
                faulthandler.dump_traceback_later(1, file=stacks)
            return result

    model = LitellmTextbasedModel(
        model_name="openai/" + tag,
        model_kwargs={
            "api_base": proxy.rstrip("/") + "/v1",
            "api_key": "ollama",
            "timeout": request_timeout_s,
            "max_retries": 0,
        },
        cost_tracking="ignore_errors", action_regex=r"```bash\s*\n(.*?)\n```",
    )
    if litellm.Timeout not in model.abort_exceptions:
        model.abort_exceptions.append(litellm.Timeout)
    agent = RecordedAgent(
        model, LocalEnvironment(cwd=str(Path.cwd()), timeout=60),
        system_template=("You are a coding agent working in the current directory. "
                         "Use exactly one bash action each turn, inside a fenced block named bash, for example ```bash\npwd\n```. "
                         "Each action runs in a fresh shell. Write the requested files and verify your work. "
                         "To finish, execute: echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"),
        instance_template="{{task}}", step_limit=60, cost_limit=0,
        output_path=Path("mini_trajectory.json"),
    )
    try:
        result = agent.run(prompt)
    except litellm.Timeout as exc:
        record(
            "request_timeout",
            limit_s=request_timeout_s,
            error_type=type(exc).__name__,
        )
        print(f"request timed out after {request_timeout_s} seconds", file=sys.stderr)
        return 3
    observed_threads.extend(t for t in threading.enumerate() if t is not threading.current_thread())
    record("agent_returned", exit_status=result.get("exit_status"), threads=[
        {"name": t.name, "ident": t.ident, "daemon": t.daemon}
        for t in threading.enumerate()
    ])
    print(result, flush=True)
    status = result.get("exit_status")
    if status == "Submitted":
        return 0
    print(f"agent terminated: {status}", file=sys.stderr)
    return 2 if status in {"LimitsExceeded", "TimeExceeded", "RepeatedFormatError"} else 1


if __name__ == "__main__":
    sys.exit(main())
