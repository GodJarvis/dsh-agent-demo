"""在独立进程中执行一个回合，使 API 可以对完整的工具循环设置时限。"""

import json
import os
import sys
from pathlib import Path

from deepseek_harness import DeepSeekHarness

PACKAGE = Path(__file__).resolve().parent


def main() -> None:
    task = json.load(sys.stdin)
    root = Path(task["directory"])
    workspace = root / "workspace"
    workspace.mkdir(exist_ok=True)
    harness = DeepSeekHarness(
        dsh_home=str(root / "harness"),
        cwd=str(workspace),
        profile="sdk-minimal",
        patches=(str(PACKAGE / "harness.patch.yml"),),
        provider="gateway",
        model=os.environ["MODEL_NAME"],
        max_tokens=int(os.environ["MODEL_MAX_TOKENS"]),
        env={
            "AGENT_PYTHON": sys.executable,
            "AGENT_TOOL_SCRIPT": str(PACKAGE / "tools.py"),
        },
    )
    try:
        if task["resume"]:
            session = harness.resume_session(root.name)
        else:
            session = harness.start_session(root.name)
        result = session.run(task["message"])
        response = {
            "reply": result.final_response,
            "finish_reason": result.finish_reason,
        }
        if result.finish_reason == "error":
            end = next(
                (e for e in reversed(result.events) if e["type"] == "turn/end"), {}
            )
            failure = end.get("data", {}).get("reason", {}).get("error", {})
            response["upstream_status"] = failure.get("status")
        json.dump(response, sys.stdout)
    finally:
        harness.close()


if __name__ == "__main__":
    main()
