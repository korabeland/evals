"""Headless entry point; the agent loop remains mini-swe-agent's own."""
import sys
from pathlib import Path
from minisweagent.agents.default import DefaultAgent
from minisweagent.environments.local import LocalEnvironment
from minisweagent.models.litellm_textbased_model import LitellmTextbasedModel


def main():
    tag, proxy, prompt = sys.argv[1:]
    model = LitellmTextbasedModel(
        model_name="openai/" + tag,
        model_kwargs={"api_base": proxy.rstrip("/") + "/v1", "api_key": "ollama", "timeout": 120},
        cost_tracking="ignore_errors", action_regex=r"```bash\s*\n(.*?)\n```",
    )
    agent = DefaultAgent(
        model, LocalEnvironment(cwd=str(Path.cwd()), timeout=60),
        system_template=("You are a coding agent working in the current directory. "
                         "Use exactly one bash action each turn, inside a fenced block named bash, for example ```bash\npwd\n```. "
                         "Each action runs in a fresh shell. Write the requested files and verify your work. "
                         "To finish, execute: echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"),
        instance_template="{{task}}", step_limit=60, cost_limit=0,
        output_path=Path("mini_trajectory.json"),
    )
    result = agent.run(prompt)
    print(result)
    status = result.get("exit_status")
    if status == "Submitted":
        return 0
    print(f"agent terminated: {status}", file=sys.stderr)
    return 2 if status in {"LimitsExceeded", "TimeExceeded", "RepeatedFormatError"} else 1


if __name__ == "__main__":
    sys.exit(main())
