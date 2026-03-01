#!/usr/bin/env python3
"""SessionStart hook: inject reload context after compaction.

When a session resumes after compaction, this reads RELOAD.md and returns
it as additionalContext so the agent immediately knows what it was working on.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from init_workspace import read_hook_stdin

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

    reload_file = Path(cwd) / WORKSPACE_DIR / "derived" / "RELOAD.md"
    if not reload_file.exists():
        sys.exit(0)

    try:
        content = reload_file.read_text().strip()
        if content:
            # Check if state was stale at compaction
            state_file = Path(cwd) / WORKSPACE_DIR / "STATE.json"
            stale_flag = False
            if state_file.exists():
                try:
                    import json as _json
                    st = _json.loads(state_file.read_text())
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
                        "Read .agent-workspace/STATE.json and .agent-workspace/EXEC_PACKET.md "
                        "for full context.\n"
                        "IMPORTANT: After resuming, verify that objective/next_actions/open_questions "
                        "still reflect reality. Update STATE.json if stale. Use /relay sync."
                    ),
                }
            }
            print(json.dumps(output))
    except Exception:
        pass

    sys.exit(0)


if __name__ == "__main__":
    main()
