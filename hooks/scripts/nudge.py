#!/usr/bin/env python3
"""SessionStart hook: nudge agent on fresh/stale workspaces.

Fires on non-compact session starts. Checks for:
  - Missing objective (existing behavior)
  - Stale state from a previous session (new)
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from init_workspace import get_config, increment_component_invocation, load_state, read_hook_stdin, save_state

WORKSPACE_DIR = ".agent-workspace"


def build_nudge_message(state: dict | None) -> str | None:
    """Build a nudge message based on workspace state. Returns None if no nudge needed."""
    if state is None:
        return None

    cfg = get_config(state)
    wk = state.get("workspace", {})
    has_objective = bool(wk.get("objective"))
    has_artifacts = len(state.get("artifacts", {})) > 0
    turn_count = state.get("turn_count", 0)
    semantic_turn = state.get("semantic_turn", 0)
    turns_stale = max(0, turn_count - semantic_turn)

    # Check staleness (even if objective is set)
    if has_objective and turns_stale > cfg["stale_session_threshold"]:
        return (
            f"Relay: workspace state is {turns_stale} turns stale from a previous session. "
            "Run /relay sync to update objective, next_actions, and open_questions."
        )

    # If objective is set and state is fresh, no nudge needed
    if has_objective:
        return None

    # No objective — nudge to set one
    if has_artifacts or turn_count > 0:
        return (
            f"Relay workspace active ({turn_count} turns, "
            f"{len(state.get('artifacts', {}))} artifacts) but no objective set. "
            "Run /relay objective <goal> or /relay sync to set one."
        )

    return (
        "Relay workspace exists but has no objective. "
        "When you start working, run /relay objective <goal> to set one."
    )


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
        increment_component_invocation(state, "nudge")
        save_state(ws, state)
        msg = build_nudge_message(state)

        marker_tip = (
            "Tip: Drop <!-- relay:objective your goal --> or "
            "<!-- relay:next action item --> in your responses to auto-update "
            "workspace state. Supported: objective, next, question, hypothesis, done."
        )

        # Pick up deferred notifications from Stop hook
        notif_path = ws / "derived" / "notifications.txt"
        deferred = ""
        if notif_path.exists():
            deferred = notif_path.read_text().strip()
            notif_path.unlink()

        parts = [p for p in [msg, deferred, marker_tip] if p]
        context = "\n".join(parts)

        output = {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": context,
            }
        }
        print(json.dumps(output))
    except Exception as exc:
        try:
            from init_workspace import log_error
            log_error(Path(cwd) / ".agent-workspace", "nudge", exc)
        except Exception:
            pass

    sys.exit(0)


if __name__ == "__main__":
    main()
