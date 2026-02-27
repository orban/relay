---
title: "feat: Package workspace protocol as relay plugin"
type: feat
date: 2026-02-27
---

# Package workspace protocol as `relay` plugin

## Overview

Repackage the Execution Packet Workspace Protocol (currently loose Python scripts in `~/.claude/hooks/workspace/` with manual `settings.json` entries) as a proper Claude Code plugin called `relay`. The plugin owns all workspace hooks, provides a `/relay` slash command for manual interaction, and includes a skill that replaces the CLAUDE.md recovery instructions. A migration script removes the old manual setup.

## Problem statement

The current setup works but is fragile:
- Hook scripts are loose files in `~/.claude/hooks/workspace/` with hardcoded paths in `settings.json`
- Recovery instructions are manually added to `~/.claude/CLAUDE.md`
- Can't be shared, versioned, or installed on another machine without repeating the setup
- No way to interact with the workspace directly (view status, reset, etc.)

## Proposed solution

A self-contained plugin at `~/.claude/plugins/local/relay/` that:
1. Registers all hooks via `hooks/hooks.json` (no settings.json edits)
2. Exposes `/relay` command for status/reset/pack operations
3. Includes a skill that auto-injects recovery instructions (replaces CLAUDE.md section)
4. Ships a migration script to clean up the old manual setup

## Structure

```
relay/
├── .claude-plugin/
│   └── plugin.json
├── commands/
│   └── relay.md                # /relay command
├── skills/
│   └── workspace-recovery/
│       └── SKILL.md            # post-compaction recovery instructions
├── hooks/
│   ├── hooks.json              # hook registrations
│   └── scripts/
│       ├── init_workspace.py   # shared library
│       ├── post_tool_use.py    # PostToolUse: register artifacts
│       ├── pre_compact.py      # PreCompact: snapshot before compaction
│       ├── pack.py             # Stop/SubagentStop: rebuild derived files
│       └── reload.py           # SessionStart: inject context after compaction
└── scripts/
    └── migrate.sh              # remove old setup
```

## Implementation phases

### Phase 1: Scaffold plugin

Create the directory structure and manifest.

**Files:**
- `relay/.claude-plugin/plugin.json`

```json
{
  "name": "relay",
  "version": "1.0.0",
  "description": "Persists structured agent state across compaction events",
  "author": { "name": "ryo" },
  "keywords": ["workspace", "compaction", "state", "recovery"]
}
```

### Phase 2: Move hook scripts

Copy existing scripts from `~/.claude/hooks/workspace/` into `relay/hooks/scripts/`, then update path references to use `${CLAUDE_PLUGIN_ROOT}`.

**Changes to each script:**
- `init_workspace.py` — no changes needed (pure library, no path assumptions)
- `post_tool_use.py` — no changes (uses `sys.path.insert` relative to `__file__`)
- `pre_compact.py` — no changes (same reason)
- `pack.py` — no changes (same reason)
- `reload.py` — no changes (same reason)

All scripts already resolve paths dynamically:
- `sys.path.insert(0, str(Path(__file__).parent))` for importing `init_workspace`
- `cwd` from hook stdin JSON for workspace location

The only hardcoded paths are in settings.json commands, which move to hooks.json with `${CLAUDE_PLUGIN_ROOT}`.

**File:** `relay/hooks/hooks.json`

```json
{
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "Write|Edit",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/post_tool_use.py",
            "timeout": 10
          }
        ]
      }
    ],
    "PreCompact": [
      {
        "matcher": "*",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/pre_compact.py",
            "timeout": 15
          }
        ]
      }
    ],
    "SessionStart": [
      {
        "matcher": "compact",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/reload.py",
            "timeout": 10
          }
        ]
      }
    ],
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/pack.py",
            "timeout": 15
          }
        ]
      }
    ],
    "SubagentStop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/pack.py",
            "timeout": 15
          }
        ]
      }
    ]
  }
}
```

### Phase 3: Create `/relay` command

A slash command that reads workspace state and presents it, or performs actions.

**File:** `relay/commands/relay.md`

The command accepts an optional argument: `status` (default), `reset`, or `pack`.

- **`/relay`** or **`/relay status`** — Read `.agent-workspace/STATE.json` and display: objective, status, artifact count, working set, turn count, compaction count, open questions, next actions.
- **`/relay reset`** — Delete `.agent-workspace/` directory and confirm. Fresh start.
- **`/relay pack`** — Manually trigger a pack: rebuild INDEX.md, EXEC_PACKET.md, append TASKLOG.md from current state.

### Phase 4: Create workspace-recovery skill

Replaces the "Workspace recovery after compaction" section currently in `~/.claude/CLAUDE.md`.

**File:** `relay/skills/workspace-recovery/SKILL.md`

Auto-activates when `.agent-workspace/` exists in the project root. Tells the agent:
1. After compaction, read `derived/RELOAD.md` first (injected automatically by SessionStart hook)
2. If context seems incomplete, read STATE.json, EXEC_PACKET.md, TASKLOG.md
3. Trust STATE.json as source of truth for artifact handles
4. The `/relay` command is available for manual workspace interaction

### Phase 5: Migration script

**File:** `relay/scripts/migrate.sh`

Removes the old manual setup:
1. Remove workspace hook entries from `~/.claude/settings.json` (the 5 entries referencing `~/.claude/hooks/workspace/*.py`)
2. Remove the "Workspace recovery after compaction" section from `~/.claude/CLAUDE.md`
3. Remove `~/.claude/hooks/workspace/` directory
4. Print summary of what was removed

**Does NOT remove:**
- The `dcg` PreToolUse Bash guard (unrelated)
- The transcript backup PreCompact hook (`pre-compact.py` in parent dir)
- The macOS notification Stop hook (unrelated)
- The `.agent-workspace` entry in global gitignore (still needed)

### Phase 6: Install and verify

1. Symlink or register the plugin: `claude plugins add /path/to/relay`
2. Run migration script: `bash relay/scripts/migrate.sh`
3. Verify hooks fire correctly (write a file, check PostToolUse registers it)
4. Verify `/relay` command works
5. Verify skill appears in skill list

## Acceptance criteria

- [x] Plugin installs and hooks auto-register without manual settings.json edits
- [x] `/relay` shows workspace status, `/relay reset` clears state
- [x] Workspace-recovery skill auto-activates when `.agent-workspace/` exists
- [x] Migration script cleanly removes old hooks from settings.json without breaking other hooks
- [x] All hooks still fire correctly (PostToolUse, PreCompact, SessionStart, Stop, SubagentStop)
- [x] Compaction recovery still works end-to-end (the canary test)

## Dependencies and risks

- **Plugin installation method**: Need to verify how local plugins are registered (symlink vs `claude plugins add` vs manual path in settings)
- **Hook double-firing**: If migration isn't run, old and new hooks both fire. Migration script should be mandatory or the plugin should detect and warn.
- **`${CLAUDE_PLUGIN_ROOT}` expansion**: Need to verify this actually works in hooks.json commands for Python scripts (confirmed from research — it does)

## References

- Existing hooks: `~/.claude/hooks/workspace/*.py`
- Current settings: `~/.claude/settings.json`
- Plugin structure reference: plugin-dev:plugin-structure skill
- Example plugins with hooks: compound-engineering, phone-a-friend
