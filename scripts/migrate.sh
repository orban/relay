#!/usr/bin/env bash
# migrate.sh — Remove old manual workspace hooks and CLAUDE.md instructions.
#
# This script is idempotent: safe to run multiple times.
# It preserves all non-workspace hooks (dcg, transcript backup, notification).

set -euo pipefail

SETTINGS="$HOME/.claude/settings.json"
CLAUDE_MD="$HOME/.claude/CLAUDE.md"
HOOKS_DIR="$HOME/.claude/hooks/workspace"
CACHE_LINK="$HOME/.claude/plugins/cache/ryo-marketplace/relay/1.0.0"
PLUGIN_SOURCE="$(cd "$(dirname "$0")/.." && pwd)"

echo "relay migration: removing old manual workspace setup"
echo "===================================================="
echo ""

# --- 1. Remove workspace hooks from settings.json ---

if [ -f "$SETTINGS" ]; then
    # Use python3 (available on macOS) for safe JSON manipulation
    python3 - "$SETTINGS" <<'PYEOF'
import json
import sys
import shutil
from datetime import datetime

settings_path = sys.argv[1]

with open(settings_path) as f:
    settings = json.load(f)

hooks = settings.get("hooks", {})
changed = False

# Remove PostToolUse entry that references workspace/post_tool_use.py
if "PostToolUse" in hooks:
    before = len(hooks["PostToolUse"])
    hooks["PostToolUse"] = [
        entry for entry in hooks["PostToolUse"]
        if not any("hooks/workspace/" in h.get("command", "") for h in entry.get("hooks", []))
    ]
    if not hooks["PostToolUse"]:
        del hooks["PostToolUse"]
    if len(hooks.get("PostToolUse", [])) != before:
        changed = True

# Remove workspace pre_compact from PreCompact (keep transcript backup pre-compact.py)
if "PreCompact" in hooks:
    for entry in hooks["PreCompact"]:
        before = len(entry.get("hooks", []))
        entry["hooks"] = [
            h for h in entry.get("hooks", [])
            if "hooks/workspace/" not in h.get("command", "")
        ]
        if len(entry["hooks"]) != before:
            changed = True
    # Remove empty entries
    hooks["PreCompact"] = [e for e in hooks["PreCompact"] if e.get("hooks")]
    if not hooks["PreCompact"]:
        del hooks["PreCompact"]

# Remove SessionStart entry that references workspace/reload.py
if "SessionStart" in hooks:
    before = len(hooks["SessionStart"])
    hooks["SessionStart"] = [
        entry for entry in hooks["SessionStart"]
        if not any("hooks/workspace/" in h.get("command", "") for h in entry.get("hooks", []))
    ]
    if not hooks["SessionStart"]:
        del hooks["SessionStart"]
    if len(hooks.get("SessionStart", [])) != before:
        changed = True

# Remove workspace pack.py from Stop (keep notification hook)
if "Stop" in hooks:
    before = len(hooks["Stop"])
    hooks["Stop"] = [
        entry for entry in hooks["Stop"]
        if not any("hooks/workspace/" in h.get("command", "") for h in entry.get("hooks", []))
    ]
    if not hooks["Stop"]:
        del hooks["Stop"]
    if len(hooks.get("Stop", [])) != before:
        changed = True

# Remove SubagentStop entirely (only had workspace pack.py)
if "SubagentStop" in hooks:
    before = len(hooks["SubagentStop"])
    hooks["SubagentStop"] = [
        entry for entry in hooks["SubagentStop"]
        if not any("hooks/workspace/" in h.get("command", "") for h in entry.get("hooks", []))
    ]
    if not hooks["SubagentStop"]:
        del hooks["SubagentStop"]
    if len(hooks.get("SubagentStop", [])) != before:
        changed = True

if changed:
    # Backup before modifying
    backup = settings_path + f".bak.{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    shutil.copy2(settings_path, backup)
    with open(settings_path, "w") as f:
        json.dump(settings, f, indent=2)
        f.write("\n")
    print(f"  settings.json: removed workspace hooks (backup: {backup})")
else:
    print("  settings.json: no workspace hooks found (already clean)")
PYEOF
else
    echo "  settings.json: not found at $SETTINGS"
fi

# --- 2. Remove workspace recovery section from CLAUDE.md ---

if [ -f "$CLAUDE_MD" ]; then
    # Remove the "# Workspace recovery after compaction" section
    python3 - "$CLAUDE_MD" <<'PYEOF'
import sys
import shutil
from datetime import datetime

path = sys.argv[1]
with open(path) as f:
    content = f.read()

marker = "# Workspace recovery after compaction"
if marker in content:
    # Find the section start
    idx = content.index(marker)
    # Find the next top-level heading (# ) or end of file
    rest = content[idx + len(marker):]
    next_heading = -1
    for i, line in enumerate(rest.split("\n")):
        if i > 0 and line.startswith("# ") and not line.startswith("##"):
            # Calculate position
            next_heading = idx + len(marker) + sum(len(l) + 1 for l in rest.split("\n")[:i])
            break

    if next_heading > 0:
        new_content = content[:idx].rstrip() + "\n" + content[next_heading:]
    else:
        new_content = content[:idx].rstrip() + "\n"

    backup = path + f".bak.{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    shutil.copy2(path, backup)
    with open(path, "w") as f:
        f.write(new_content)
    print(f"  CLAUDE.md: removed workspace recovery section (backup: {backup})")
else:
    print("  CLAUDE.md: no workspace recovery section found (already clean)")
PYEOF
else
    echo "  CLAUDE.md: not found at $CLAUDE_MD"
fi

# --- 3. Symlink plugin cache to source directory ---
#
# Claude Code resolves CLAUDE_PLUGIN_ROOT from the cache path, not installPath.
# This symlink makes the cache path resolve to the source directory so hooks,
# commands, and skills load directly from the working copy.

if [ -L "$CACHE_LINK" ]; then
    existing="$(readlink "$CACHE_LINK")"
    if [ "$existing" = "$PLUGIN_SOURCE" ]; then
        echo "  cache symlink: already points to $PLUGIN_SOURCE"
    else
        rm "$CACHE_LINK"
        ln -s "$PLUGIN_SOURCE" "$CACHE_LINK"
        echo "  cache symlink: updated to $PLUGIN_SOURCE (was $existing)"
    fi
elif [ -d "$CACHE_LINK" ]; then
    rm -r "$CACHE_LINK"
    ln -s "$PLUGIN_SOURCE" "$CACHE_LINK"
    echo "  cache symlink: replaced stale cache with link to $PLUGIN_SOURCE"
else
    mkdir -p "$(dirname "$CACHE_LINK")"
    ln -s "$PLUGIN_SOURCE" "$CACHE_LINK"
    echo "  cache symlink: created -> $PLUGIN_SOURCE"
fi

# --- 4. Remove old hook scripts ---

if [ -d "$HOOKS_DIR" ]; then
    rm -r "$HOOKS_DIR"
    echo "  hooks/workspace/: removed directory"
else
    echo "  hooks/workspace/: not found (already clean)"
fi

echo ""
echo "Migration complete. The relay plugin now owns all workspace hooks."
echo "  Plugin source: $PLUGIN_SOURCE"
echo "  Cache symlink: $CACHE_LINK -> $PLUGIN_SOURCE"
echo ""
echo "What was preserved:"
echo "  - dcg PreToolUse Bash guard"
echo "  - transcript backup PreCompact hook (pre-compact.py)"
echo "  - macOS notification Stop hook"
echo "  - .agent-workspace in global gitignore"
