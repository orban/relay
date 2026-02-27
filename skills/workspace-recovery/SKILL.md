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

Use `/relay` to view current workspace status, `/relay reset` to start fresh, or `/relay pack` to manually trigger a pack cycle.

## Recovery via entire rewind

If the project uses [entire](https://github.com/anthropics/entire) for git-based session checkpoints, relay state is automatically included in checkpoints created before each compaction.

When you run `entire rewind --to <checkpoint>`, git restores the `.agent-workspace/` files to the exact state they had at that point. No extra recovery steps are needed — just read `STATE.json` and `EXEC_PACKET.md` as usual.

The PreCompact hook also writes a summary to `.entire/metadata/{session}/relay-context.md`, which `entire explain` can use to show relay's structured context (objective, artifacts, working set) alongside its own session summaries.
