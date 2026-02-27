---
name: relay
description: View and manage the relay workspace state (.agent-workspace/)
argument-hint: "[status|reset|pack]"
---

# /relay — Workspace state manager

The user has invoked the `/relay` command. Check the argument to determine what to do.

## /relay (no args) or /relay status

Read `.agent-workspace/STATE.json` and display a concise status report:

- **Objective**: workspace.objective (or "Not set")
- **Status**: workspace.status
- **Hypothesis**: workspace.hypothesis (or "None")
- **Artifacts**: count of artifacts, count in working set
- **Turns**: turn_count
- **Compactions**: compaction_count
- **Open questions**: list workspace.open_questions
- **Next actions**: list workspace.next_actions

If `.agent-workspace/` doesn't exist, say: "No relay workspace in this project. One will be created automatically when you start working."

## /relay reset

Delete the `.agent-workspace/` directory entirely using `rm -r .agent-workspace`. Confirm to the user: "Workspace reset. A fresh one will be created on your next file write or edit."

## /relay pack

Manually trigger a pack cycle. Read `.agent-workspace/STATE.json`, then:

1. Rebuild `INDEX.md` from all artifacts in state
2. Rebuild `EXEC_PACKET.md` from current workspace fields
3. Append a turn entry to `TASKLOG.md`
4. Increment `turn_count` and save state

Do this by running: `python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/pack.py` with appropriate JSON on stdin. Or just do it directly by reading and writing the files yourself — the format is straightforward markdown.

After packing, show: "Packed. Turn [N], [X] artifacts, [Y] in working set."
