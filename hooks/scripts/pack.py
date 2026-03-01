#!/usr/bin/env python3
"""Stop/SubagentStop hook: PACK step at end of each turn.

Updates:
  - INDEX.md from current artifacts in STATE.json
  - EXEC_PACKET.md from current workspace state
  - Appends a turn entry to TASKLOG.md
  - Increments turn_count
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from init_workspace import ensure_workspace, load_state, save_state, read_hook_stdin

try:
    from entire_bridge import detect_entire, write_relay_context
except ImportError:

    def detect_entire(cwd: str) -> bool:  # noqa: ARG001
        return False

    def write_relay_context(cwd: str, session_id: str, state: dict) -> None:  # noqa: ARG001
        pass


def rebuild_index(ws: Path, state: dict):
    """Regenerate INDEX.md from all artifacts."""
    artifacts = state.get("artifacts", {})
    lines = [
        "# Artifact Index",
        "",
        "> Master registry of all artifacts produced during this session.",
        "",
        "| ID | Kind | Path | Tags | Parent | Created |",
        "|----|------|------|------|--------|---------|",
    ]
    for aid, art in sorted(artifacts.items()):
        tags = ", ".join(art.get("tags", []))
        parent = art.get("parent") or "-"
        created = art.get("provenance", {}).get("created", art.get("last_modified", "?"))
        # Truncate created to just date+time
        if "T" in created:
            created = created.split("T")[0] + " " + created.split("T")[1][:8]
        lines.append(
            f"| `{aid}` | {art.get('kind', '?')} | `{art.get('path', '?')}` "
            f"| {tags or '-'} | {parent} | {created} |"
        )
    lines += ["", "---", "", "_Auto-updated by workspace hooks._", ""]
    (ws / "INDEX.md").write_text("\n".join(lines))


def rebuild_exec_packet(ws: Path, state: dict):
    """Regenerate EXEC_PACKET.md from workspace state."""
    wk = state.get("workspace", {})
    artifacts = state.get("artifacts", {})
    working = state.get("working_set", [])
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    lines = [
        "# Execution Packet",
        "",
        "> Structured state that survives compaction. Read this after every context reload.",
        "",
        "## Current Objective",
        "",
        wk.get("objective") or "_Not set._",
        "",
        "## Active Hypothesis",
        "",
        wk.get("hypothesis") or "_None._",
        "",
        "## Open Questions",
        "",
    ]
    for q in wk.get("open_questions", []):
        lines.append(f"- {q}")
    if not wk.get("open_questions"):
        lines.append("_None._")

    lines += ["", "## Next Actions", ""]
    for a in wk.get("next_actions", []):
        lines.append(f"- [ ] {a}")
    if not wk.get("next_actions"):
        lines.append("_None._")

    lines += ["", "## Working Set", "", "| ID | Kind | Path | Tags |", "|----|------|------|------|"]
    for aid in working:
        art = artifacts.get(aid, {})
        tags = ", ".join(art.get("tags", []))
        lines.append(
            f"| `{aid}` | {art.get('kind', '?')} | `{art.get('path', '?')}` | {tags or '-'} |"
        )
    if not working:
        lines.append("| - | - | - | - |")

    lines += [
        "",
        "## Recent Decisions",
        "",
        "_See TASKLOG.md for history._",
        "",
        "---",
        "",
        "**Reminder:** Hooks auto-track file artifacts, but objective, next_actions,",
        "open_questions, and hypothesis are YOUR responsibility. Update STATE.json",
        "when goals change, phases shift, or compaction is near. Use `/relay sync`.",
        "",
        f"_Auto-updated by workspace hooks. Last pack: {now}._",
        "",
    ]
    (ws / "EXEC_PACKET.md").write_text("\n".join(lines))


MAX_TASKLOG_TURNS = 50


def cleanup_stale_artifacts(cwd: str, state: dict):
    """Remove artifacts whose files no longer exist on disk."""
    artifacts = state.get("artifacts", {})
    working = state.get("working_set", [])
    stale = []
    for aid, art in artifacts.items():
        path = art.get("path", "")
        if not path:
            continue
        full = Path(cwd) / path if not Path(path).is_absolute() else Path(path)
        if not full.exists():
            stale.append(aid)
    for aid in stale:
        del artifacts[aid]
        if aid in working:
            working.remove(aid)


def append_tasklog(ws: Path, state: dict, hook_data: dict):
    """Append a turn summary to TASKLOG.md, pruning old entries beyond the cap."""
    turn = state.get("turn_count", 0) + 1
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    wk = state.get("workspace", {})
    n_artifacts = len(state.get("artifacts", {}))
    n_working = len(state.get("working_set", []))

    # Extract a short context line from the last assistant message if available
    last_msg = hook_data.get("last_assistant_message", "")
    summary_line = ""
    if last_msg:
        # First non-empty line, truncated
        for line in last_msg.strip().split("\n"):
            line = line.strip()
            if line and not line.startswith("#") and not line.startswith("|"):
                summary_line = line[:120]
                if len(line) > 120:
                    summary_line += "..."
                break

    entry = [
        f"\n## Turn {turn} — {now}",
        "",
        f"- **Status:** {wk.get('status', 'unknown')}",
        f"- **Artifacts:** {n_artifacts} total, {n_working} in working set",
    ]
    if summary_line:
        entry.append(f"- **Context:** {summary_line}")
    entry.append("")

    tasklog = ws / "TASKLOG.md"
    with open(tasklog, "a") as f:
        f.write("\n".join(entry))

    # Prune to last MAX_TASKLOG_TURNS entries
    prune_tasklog(tasklog)


def prune_tasklog(tasklog: Path):
    """Keep only the header and last MAX_TASKLOG_TURNS turn entries."""
    content = tasklog.read_text()
    parts = content.split("\n## Turn ")
    header = parts[0]
    entries = parts[1:]
    if len(entries) <= MAX_TASKLOG_TURNS:
        return
    kept = entries[-MAX_TASKLOG_TURNS:]
    tasklog.write_text(header + "\n## Turn ".join([""] + kept))


def main():
    hook_data = read_hook_stdin()
    if not hook_data:
        sys.exit(0)

    cwd = hook_data.get("cwd", "")
    if not cwd:
        sys.exit(0)

    # Guard against recursive stop hooks
    if hook_data.get("stop_hook_active", False):
        sys.exit(0)

    try:
        ws = ensure_workspace(cwd)
        state = load_state(ws)

        # Skip if nothing changed since last pack
        if state.get("last_updated") and state.get("last_pack_turn"):
            if state["last_updated"] <= state["last_pack_turn"]:
                sys.exit(0)

        # Remove artifacts whose files no longer exist
        cleanup_stale_artifacts(cwd, state)

        rebuild_index(ws, state)
        rebuild_exec_packet(ws, state)
        append_tasklog(ws, state, hook_data)

        # Bump turn count
        state["turn_count"] = state.get("turn_count", 0) + 1
        state["last_pack_turn"] = datetime.now().isoformat()

        save_state(ws, state)

        if detect_entire(cwd):
            session_id = hook_data.get("session_id", "")
            write_relay_context(cwd, session_id, state)
    except Exception:
        pass  # Never block the stop event

    sys.exit(0)


if __name__ == "__main__":
    main()
