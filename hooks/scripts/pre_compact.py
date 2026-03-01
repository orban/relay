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


def build_reload_snippet(state: dict) -> str:
    """Build a minimal markdown snippet the agent can read after compaction."""
    ws = state.get("workspace", {})
    lines = [
        "# RELOAD — Post-Compaction Context",
        "",
        f"_Generated: {datetime.now().isoformat()}_",
        f"_Compaction #{state.get('compaction_count', 0) + 1}_",
        "",
        "## Objective",
        "",
        ws.get("objective") or "_Not set._",
        "",
        "## Hypothesis",
        "",
        ws.get("hypothesis") or "_None._",
        "",
        "## Open Questions",
        "",
    ]
    for q in ws.get("open_questions", []):
        lines.append(f"- {q}")
    if not ws.get("open_questions"):
        lines.append("_None._")

    lines += ["", "## Next Actions", ""]
    for a in ws.get("next_actions", []):
        lines.append(f"- {a}")
    if not ws.get("next_actions"):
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

    lines += [
        "",
        "## Instructions",
        "",
        "Read `.agent-workspace/STATE.json` for full state.",
        "Read `.agent-workspace/EXEC_PACKET.md` for narrative context.",
        "Read `.agent-workspace/TASKLOG.md` for history.",
    ]

    # Add staleness info
    current_turn = state.get("turn_count", 0)
    semantic_turn = state.get("semantic_turn", 0)
    turns_stale = max(0, current_turn - semantic_turn)
    if turns_stale > 5:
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

        # Bump compaction count
        state["compaction_count"] = state.get("compaction_count", 0) + 1

        # Write reload snippet
        reload_content = build_reload_snippet(state)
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
    except Exception:
        pass  # Never interfere with compaction

    sys.exit(0)


if __name__ == "__main__":
    main()
