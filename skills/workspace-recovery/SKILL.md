---
name: workspace-recovery
description: Recover workspace context after compaction when .agent-workspace/ exists in the project root
---

# Workspace recovery after compaction

This skill activates when `.agent-workspace/` exists in the project root. It tells you how to recover context after a compaction event.

## What is relay?

Relay is a hook-driven system that persists structured agent state across compaction events. Hooks automatically:
- Register file artifacts when you write or edit files (PostToolUse)
- Rebuild derived files at the end of each turn (Stop/SubagentStop)
- Snapshot state before compaction (PreCompact)
- Inject a reload snippet after compaction (SessionStart)

**What hooks do NOT do:** Hooks track file-level artifacts only. They cannot update your objective, next actions, open questions, or hypothesis. That's your job.

## Keeping semantic state current

The hooks handle the mechanical tracking, but you are responsible for keeping the narrative state current. This means updating `workspace.objective`, `workspace.next_actions`, `workspace.open_questions`, `workspace.hypothesis`, and `workspace.status` in STATE.json.

**When to update semantic state:**

- When the user gives you a new goal or changes direction — set `objective` and `next_actions`
- When you finish a phase and are about to start the next — update `next_actions`, clear completed items
- When you discover new unknowns — add to `open_questions`
- When you form or invalidate a hypothesis — update `hypothesis`
- Before handing off to a subagent or restarting work — make sure state reflects the current situation
- When context is getting long and compaction might be near — proactively sync state

**How to update:** Edit `.agent-workspace/STATE.json` directly — update the `workspace` object's fields. Or use `/relay sync` to do a guided update of all fields at once.

## After compaction

The SessionStart hook automatically injects `RELOAD.md` as additional context. This gives you the objective, hypothesis, open questions, next actions, and working set.

If that context seems incomplete, read these files in order:

1. `.agent-workspace/derived/RELOAD.md` — minimal reload snippet
2. `.agent-workspace/STATE.json` — full structured state (artifacts, provenance, working set IDs)
3. `.agent-workspace/EXEC_PACKET.md` — narrative summary of current state
4. `.agent-workspace/TASKLOG.md` — append-only history of what happened each turn

Trust `STATE.json` as the source of truth for artifact handles and workspace state.

## Managing state

The workspace tracks your objective, hypothesis, open questions, and next actions in `STATE.json` under the `workspace` key. You can update these directly by editing STATE.json when the user sets or changes goals.

Use `/relay` to view current workspace status, `/relay sync` to update all workspace fields, `/relay reset` to start fresh, or `/relay pack` to manually trigger a pack cycle.

## Recovery via entire rewind

If the project uses [entire](https://github.com/anthropics/entire) for git-based session checkpoints, relay state is automatically included in checkpoints created before each compaction.

When you run `entire rewind --to <checkpoint>`, git restores the `.agent-workspace/` files to the exact state they had at that point. No extra recovery steps are needed — just read `STATE.json` and `EXEC_PACKET.md` as usual.

The PreCompact hook also writes a summary to `.entire/metadata/{session}/relay-context.md`, which `entire explain` can use to show relay's structured context (objective, artifacts, working set) alongside its own session summaries.
