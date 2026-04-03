#!/usr/bin/env python3
"""SessionStart hook: inject reload context after compaction.

When a session resumes after compaction, this reads RELOAD.md and returns
it as additionalContext so the agent immediately knows what it was working on.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from init_workspace import increment_component_invocation, load_state, read_hook_stdin, save_state

WORKSPACE_DIR = ".agent-workspace"


def main():
    hook_data = read_hook_stdin()
    if not hook_data:
        sys.exit(0)

    source = hook_data.get("source", "")
    cwd = hook_data.get("cwd", "")

    # Only inject on compact-triggered resumes
    if source != "compact" or not cwd:
        sys.exit(0)

    ws = Path(cwd) / WORKSPACE_DIR
    if not ws.exists():
        sys.exit(0)

    try:
        state = load_state(ws)
        increment_component_invocation(state, "reload")
        save_state(ws, state)
    except Exception:
        pass

    reload_file = ws / "derived" / "RELOAD.md"
    if not reload_file.exists():
        sys.exit(0)

    try:
        content = reload_file.read_text().strip()
        if content:
            # Check if state was stale at compaction
            state_file = ws / "STATE.json"
            stale_flag = False
            if state_file.exists():
                try:
                    st = json.loads(state_file.read_text())
                    stale_flag = st.get("stale_at_compaction", False)
                except Exception:
                    pass

            urgency = ""
            if stale_flag:
                urgency = (
                    "\nURGENT: State was stale when compaction happened. "
                    "The reload context above may be inaccurate. "
                    "Run /relay sync NOW before doing anything else.\n"
                )

            output = {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": (
                        "=== WORKSPACE RELOAD (post-compaction) ===\n"
                        f"{content}\n"
                        "=== END RELOAD ===\n"
                        f"{urgency}"
                        "Follow the 'After Resuming' checklist above. "
                        "Do NOT skip step 3 (/relay sync)."
                    ),
                }
            }
            print(json.dumps(output))
    except Exception as exc:
        try:
            from init_workspace import log_error
            log_error(Path(cwd) / ".agent-workspace", "reload", exc)
        except Exception:
            pass

    sys.exit(0)


if __name__ == "__main__":
    main()
