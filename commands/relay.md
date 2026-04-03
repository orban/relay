---
name: relay
description: View and manage the relay workspace state (.agent-workspace/)
argument-hint: "[status|sync|reset|pack|forget|objective|costs]"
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

## /relay sync

Update all semantic workspace fields to reflect the current situation. This is the most important command — it ensures your narrative state matches reality before compaction, handoff, or a new phase of work.

1. Read `.agent-workspace/STATE.json`
2. Assess the current state of the conversation: what's the active goal? What just happened? What's next? What's unresolved?
3. Update all of these fields in `workspace`:
   - `objective` — the current top-level goal (what are we trying to accomplish?)
   - `status` — one of: `idle`, `in_progress`, `blocked`, `completed`
   - `hypothesis` — current working theory or approach (null if none)
   - `next_actions` — concrete next steps as an array of strings
   - `open_questions` — unresolved unknowns or decisions as an array of strings
4. Save state

Show a brief summary of what you set each field to, so the user can confirm it looks right.

Note: This is a *semantic* operation. Don't just copy the old values — actually reflect on where things stand and write fresh, accurate state.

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

## /relay forget <path-or-id>

Remove an artifact from the working set (and optionally from the registry).

1. Read `.agent-workspace/STATE.json`
2. Find the artifact by file path or artifact ID (e.g. `a_82074b38`)
3. Remove it from `working_set`
4. Remove it from `artifacts`
5. Save state

Show: "Forgot [path]. [X] artifacts remain, [Y] in working set."

If the path/ID isn't found, say: "No artifact found matching '[input]'."

## /relay objective <text>

Set or update the workspace objective.

1. Read `.agent-workspace/STATE.json`
2. Set `workspace.objective` to the provided text
3. Save state

Show: 'Objective set: "[text]"'

If no text is provided, show the current objective (or "Not set").

## /relay costs

Show an estimated operational cost attribution by relay component.

1. Read `.agent-workspace/STATE.json`
2. Read invocation counters from `metrics.component_invocations`
3. Read per-component unit costs from `config.cost_model` (fallback to defaults for missing/invalid values)
4. Compute `estimated_cost = invocations * unit_cost` for each component
5. Show a table with:
   - component
   - invocation count
   - unit cost
   - estimated subtotal
6. Show the total estimated cost and assumptions:
   - values are modeled estimates, not measured cloud billing data
   - numbers are deterministic given current counters + config

If no workspace exists, say: "No relay workspace in this project yet, so no cost attribution is available."

## /relay accept

**Deprecated.** Suggestions from async LLM extraction now auto-apply during the pack cycle (Stop hook). If the user runs this command, say: "Suggestions now auto-apply — no action needed."
