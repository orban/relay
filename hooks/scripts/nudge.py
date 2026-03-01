#!/usr/bin/env python3
"""SessionStart hook: nudge agent to set objective on fresh workspaces.

Fires on non-compact session starts. If .agent-workspace/ exists and
workspace.objective is null, injects a reminder to set one.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from init_workspace import load_state, read_hook_stdin

WORKSPACE_DIR = ".agent-workspace"


def main():
    hook_data = read_hook_stdin()
    if not hook_data:
        sys.exit(0)

    cwd = hook_data.get("cwd", "")
    if not cwd:
        sys.exit(0)

    # Don't fire on compact resumes — reload.py handles those
    source = hook_data.get("source", "")
    if source == "compact":
        sys.exit(0)

    ws = Path(cwd) / WORKSPACE_DIR
    if not ws.exists():
        sys.exit(0)

    try:
        state = load_state(ws)
        wk = state.get("workspace", {})

        if wk.get("objective"):
            sys.exit(0)

        has_artifacts = len(state.get("artifacts", {})) > 0
        turn_count = state.get("turn_count", 0)

        if has_artifacts or turn_count > 0:
            msg = (
                f"Relay workspace active ({turn_count} turns, "
                f"{len(state.get('artifacts', {}))} artifacts) but no objective set. "
                "Run /relay objective <goal> or /relay sync to set one."
            )
        else:
            msg = (
                "Relay workspace exists but has no objective. "
                "When you start working, run /relay objective <goal> to set one."
            )

        output = {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": msg,
            }
        }
        print(json.dumps(output))
    except Exception:
        pass

    sys.exit(0)


if __name__ == "__main__":
    main()
