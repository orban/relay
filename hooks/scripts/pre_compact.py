#!/usr/bin/env python3
"""PreCompact hook: snapshot workspace state before compaction.

Runs before context is wiped. Cannot block compaction — just captures state.
Writes:
  - summaries/pre_compact_<timestamp>.md  (human-readable snapshot)
  - derived/RELOAD.md                     (minimal reload snippet for post-compaction)
  - Updates compaction_count in STATE.json
"""

import sys
from datetime import datetime
from pathlib import Path

# Add parent to path so we can import the shared module
sys.path.insert(0, str(Path(__file__).parent))
from init_workspace import ensure_workspace, load_state, save_state, read_hook_stdin

try:
    from entire_bridge import detect_entire, create_checkpoint, write_relay_context
except ImportError:
    from pathlib import Path as _Path

    def detect_entire(cwd: str) -> bool:  # noqa: ARG001
        return False

    def create_checkpoint(cwd: str, ws: _Path, reason: str) -> None:  # noqa: ARG001
        pass

    def write_relay_context(cwd: str, session_id: str, state: dict) -> None:  # noqa: ARG001
        pass


RELOAD_TASKLOG_ENTRIES = 5


def extract_recent_tasklog(ws: Path, max_entries: int = RELOAD_TASKLOG_ENTRIES) -> str:
    """Extract the last N tasklog entries as a string."""
    tasklog = ws / "TASKLOG.md"
    if not tasklog.exists():
        return ""
    content = tasklog.read_text()
    parts = content.split("\n## Turn ")
    entries = parts[1:]  # skip header
    if not entries:
        return ""
    kept = entries[-max_entries:]
    return "\n## Turn ".join([""] + kept).strip()


STALE_AT_COMPACTION_THRESHOLD = 3


def mark_staleness_at_compaction(state: dict):
    """Set stale_at_compaction flag based on current staleness."""
    current_turn = state.get("turn_count", 0)
    semantic_turn = state.get("semantic_turn", 0)
    turns_stale = max(0, current_turn - semantic_turn)
    state["stale_at_compaction"] = turns_stale > STALE_AT_COMPACTION_THRESHOLD


SNAPSHOT_MAX_LINES = 10
SNAPSHOT_MAX_BYTES = 2048
SNAPSHOT_LINE_CAP = 120


def build_file_snapshots(cwd: str, state: dict, max_bytes: int = SNAPSHOT_MAX_BYTES) -> str:
    """Build a markdown string with first N lines of each working set file."""
    artifacts = state.get("artifacts", {})
    working = state.get("working_set", [])
    if not working:
        return ""

    lines = ["# File Snapshots", "", "> First lines of working set files at compaction time.", ""]
    total_bytes = 0

    for aid in working:
        art = artifacts.get(aid, {})
        path = art.get("path", "?")
        full = Path(cwd) / path if not Path(path).is_absolute() else Path(path)

        header = f"## `{path}` ({art.get('kind', '?')})"
        lines.append(header)
        lines.append("")

        if not full.exists():
            lines.append("_File not found on disk._")
            lines.append("")
            continue

        try:
            file_lines = full.read_text(errors="replace").split("\n")[:SNAPSHOT_MAX_LINES]
            snippet = []
            for fl in file_lines:
                if len(fl) > SNAPSHOT_LINE_CAP:
                    fl = fl[:SNAPSHOT_LINE_CAP] + "..."
                snippet.append(fl)
            block = "\n".join(snippet)

            # Check size cap
            block_bytes = len(block.encode())
            if total_bytes + block_bytes > max_bytes:
                lines.append("_Skipped: snapshot size limit reached._")
                lines.append("")
                break

            total_bytes += block_bytes
            lines.append("```")
            lines.append(block)
            lines.append("```")
            lines.append("")
        except Exception:
            lines.append("_Could not read file._")
            lines.append("")

    return "\n".join(lines)


def build_reload_snippet(state: dict, ws: Path | None = None) -> str:
    """Build a minimal markdown snippet the agent can read after compaction."""
    wk = state.get("workspace", {})
    lines = [
        "# RELOAD — Post-Compaction Context",
        "",
        f"_Generated: {datetime.now().isoformat()}_",
        f"_Compaction #{state.get('compaction_count', 0)}_",
        "",
        "## Objective",
        "",
        wk.get("objective") or "_Not set._",
        "",
        "## Hypothesis",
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
        lines.append(f"- {a}")
    if not wk.get("next_actions"):
        lines.append("_None._")

    lines += ["", "## Working Set", ""]
    artifacts = state.get("artifacts", {})
    working = state.get("working_set", [])
    if working:
        lines.append("| ID | Kind | Path |")
        lines.append("|----|------|------|")
        for aid in working:
            art = artifacts.get(aid, {})
            lines.append(f"| {aid} | {art.get('kind', '?')} | {art.get('path', '?')} |")
    else:
        lines.append("_Empty._")

    # Add recent history if workspace path provided
    if ws is not None:
        history = extract_recent_tasklog(ws)
        if history:
            lines += ["", "## Recent History", "", history]

    # Recently consulted files
    recently_read = state.get("recently_read", [])
    if recently_read:
        lines += ["", "## Recently Consulted Files", ""]
        for entry in recently_read:
            lines.append(f"- `{entry.get('path', '?')}`")

    # Git context
    git_ctx = state.get("git")
    if git_ctx:
        lines += ["", "## Git Context", ""]
        lines.append(f"- **Branch:** `{git_ctx.get('branch', '?')}`")
        dirty = git_ctx.get("dirty_artifacts", [])
        if dirty:
            lines.append(f"- **Uncommitted working-set files:** {', '.join(f'`{p}`' for p in dirty)}")
        else:
            lines.append("- All working-set files are committed.")

    # Reference file snapshots if workspace is available
    if ws is not None and (ws / "derived" / "file_snapshots.md").exists():
        lines += [
            "",
            "## File Snapshots",
            "",
            "See `.agent-workspace/derived/file_snapshots.md` for first lines of working set files.",
        ]

    lines += [
        "",
        "## After Resuming",
        "",
        "1. Read `.agent-workspace/TASKLOG.md` for what happened recently",
        "2. Read `.agent-workspace/derived/file_snapshots.md` for code context (if it exists)",
        "3. Run `/relay sync` to verify and update objective, next_actions, and open_questions",
        "4. Read `.agent-workspace/STATE.json` only if you need full artifact details",
    ]

    # Add staleness info
    current_turn = state.get("turn_count", 0)
    semantic_turn = state.get("semantic_turn", 0)
    turns_stale = max(0, current_turn - semantic_turn)
    stale_at_compaction = state.get("stale_at_compaction", False)
    if stale_at_compaction:
        lines += [
            "",
            f"**STATE WAS STALE AT COMPACTION ({turns_stale} turns).** "
            "The fields above may NOT reflect reality.",
            "Run `/relay sync` immediately to update workspace state.",
        ]
    elif turns_stale > 5:
        lines += [
            "",
            f"**WARNING: Workspace state was {turns_stale} turns stale at compaction time.**",
            "The fields above likely do NOT reflect reality. Run `/relay sync` immediately.",
        ]
    else:
        lines += [
            "",
            "**Important:** Verify the fields above still reflect reality after resuming.",
            "Update STATE.json if not. Use `/relay sync` for a guided update.",
        ]
    return "\n".join(lines) + "\n"


def build_summary(state: dict, trigger: str) -> str:
    ws = state.get("workspace", {})
    lines = [
        f"# Pre-Compaction Summary",
        "",
        f"- **When:** {datetime.now().isoformat()}",
        f"- **Trigger:** {trigger}",
        f"- **Turn count:** {state.get('turn_count', 0)}",
        f"- **Artifacts:** {len(state.get('artifacts', {}))}",
        f"- **Working set:** {len(state.get('working_set', []))}",
        "",
        f"## Objective: {ws.get('objective') or 'Not set'}",
        f"## Status: {ws.get('status', 'unknown')}",
        "",
    ]
    return "\n".join(lines) + "\n"


def main():
    hook_data = read_hook_stdin()
    if not hook_data:
        sys.exit(0)

    cwd = hook_data.get("cwd", "")
    if not cwd:
        sys.exit(0)

    trigger = hook_data.get("trigger", "unknown")

    try:
        ws = ensure_workspace(cwd)
        state = load_state(ws)

        # Record this compaction's turn count for prediction
        history = state.setdefault("compaction_history", [])
        history.append(state.get("turn_count", 0))
        if len(history) > 10:
            state["compaction_history"] = history[-10:]

        # Bump compaction count
        state["compaction_count"] = state.get("compaction_count", 0) + 1

        # Write file snapshots
        snapshots = build_file_snapshots(cwd, state)
        if snapshots:
            (ws / "derived" / "file_snapshots.md").write_text(snapshots)

        # Mark staleness BEFORE building reload snippet so RELOAD.md
        # reflects the current compaction's staleness, not the previous one.
        mark_staleness_at_compaction(state)

        # Write reload snippet
        reload_content = build_reload_snippet(state, ws=ws)
        (ws / "derived" / "RELOAD.md").write_text(reload_content)

        # Write timestamped summary
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        summary = build_summary(state, trigger)
        (ws / "summaries" / f"pre_compact_{ts}.md").write_text(summary)

        save_state(ws, state)

        if detect_entire(cwd):
            session_id = hook_data.get("session_id", "")
            create_checkpoint(cwd, ws, "pre-compact")
            write_relay_context(cwd, session_id, state)
    except Exception as exc:
        try:
            from init_workspace import log_error
            log_error(Path(cwd) / ".agent-workspace", "pre_compact", exc)
        except Exception:
            pass

    sys.exit(0)


if __name__ == "__main__":
    main()
