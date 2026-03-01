#!/usr/bin/env python3
"""Background state extraction via claude --print.

Spawned by the Stop hook to asynchronously extract workspace state signals
from assistant messages. Writes suggestions to pending_suggestions.json.
"""

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

EXTRACTION_PROMPT = """\
Given this assistant message and current workspace state, extract any changes to these fields.
Return ONLY a JSON object with changed fields (omit unchanged ones):
- objective: string (what the agent is trying to accomplish)
- next_actions: list of strings (what the agent plans to do next)
- open_questions: list of strings (unresolved questions)
- hypothesis: string (current working theory)
- status: "active" or "idle"

Assistant message:
{message}

Current state:
{state}

Return JSON only, no markdown fences."""

MESSAGE_CAP = 2000
TIMEOUT = 30


def main():
    if len(sys.argv) < 4:
        sys.exit(1)

    context_path = Path(sys.argv[1])
    output_path = Path(sys.argv[2])
    turn = int(sys.argv[3])

    if not context_path.exists():
        sys.exit(1)

    try:
        ctx = json.loads(context_path.read_text())
    except (json.JSONDecodeError, OSError):
        sys.exit(1)

    message = ctx.get("message", "")[:MESSAGE_CAP]
    workspace = ctx.get("workspace", {})

    prompt = EXTRACTION_PROMPT.format(
        message=message,
        state=json.dumps(workspace, indent=2),
    )

    try:
        # Isolation flags matching eval-harness pattern:
        # - Strip CLAUDECODE to avoid nesting detection
        # - --setting-sources local: don't inherit parent session settings
        # - --strict-mcp-config: no MCP server discovery
        # - --dangerously-skip-permissions: no permission prompts (would hang)
        env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
        env["CLAUDE_NO_TELEMETRY"] = "1"
        cmd = [
            "claude", "--print",
            "--model", "haiku",
            "--setting-sources", "local",
            "--strict-mcp-config",
            "--dangerously-skip-permissions",
        ]
        result = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            env=env,
        )
        if result.returncode != 0:
            sys.exit(1)

        raw = result.stdout.strip()
        # Strip markdown fences if present
        if raw.startswith("```"):
            lines = raw.split("\n")
            raw = "\n".join(lines[1:-1] if lines[-1].startswith("```") else lines[1:])

        parsed = json.loads(raw)
        parsed["turn"] = turn
        parsed["suggested_at"] = datetime.now().isoformat()
        output_path.write_text(json.dumps(parsed, indent=2) + "\n")
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError, FileNotFoundError):
        pass  # background process — fail silently

    sys.exit(0)


if __name__ == "__main__":
    main()
