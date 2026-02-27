"""Bridge between relay workspace and entire checkpoint system.

Three functions:
  - detect_entire(cwd): fast check for entire availability
  - create_checkpoint(cwd, ws, reason): git-add workspace files + commit
  - write_relay_context(cwd, session_id, state): write relay state for entire explain
"""

import shutil
import subprocess
from datetime import datetime
from pathlib import Path

WORKSPACE_FILES = [
    "STATE.json",
    "EXEC_PACKET.md",
    "TASKLOG.md",
    "INDEX.md",
    "derived/RELOAD.md",
    "summaries/",
]


def detect_entire(cwd: str) -> bool:
    """Return True if entire is installed and configured in cwd."""
    entire_dir = Path(cwd) / ".entire"
    if not entire_dir.is_dir():
        return False
    # Must have settings to be considered active
    if not (entire_dir / "settings.json").exists():
        return False
    return shutil.which("entire") is not None


def create_checkpoint(cwd: str, ws: Path, reason: str):
    """Stage workspace files with --force and commit for entire's post-commit hook.

    Uses subprocess timeouts as safety net — this must never block the hook.
    """
    ws_rel = ws.relative_to(cwd)
    paths = [str(ws_rel / f) for f in WORKSPACE_FILES if (ws / f).exists()]
    if not paths:
        return

    try:
        subprocess.run(
            ["git", "add", "--force", "--"] + paths,
            cwd=cwd,
            capture_output=True,
            timeout=5,
        )

        # Only commit if something is staged
        result = subprocess.run(
            ["git", "diff", "--cached", "--quiet"],
            cwd=cwd,
            capture_output=True,
            timeout=3,
        )
        if result.returncode != 0:
            # There are staged changes — commit them
            msg = f"relay: {reason} checkpoint ({datetime.now().strftime('%H:%M:%S')})"
            subprocess.run(
                ["git", "commit", "-m", msg],
                cwd=cwd,
                capture_output=True,
                timeout=10,
            )
    except (subprocess.TimeoutExpired, OSError):
        pass  # Never block the hook


def write_relay_context(cwd: str, session_id: str, state: dict):
    """Write a markdown summary of relay state for entire explain."""
    if not session_id:
        return

    metadata_dir = Path(cwd) / ".entire" / "metadata" / session_id
    metadata_dir.mkdir(parents=True, exist_ok=True)

    ws = state.get("workspace", {})
    artifacts = state.get("artifacts", {})
    working = state.get("working_set", [])
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    lines = [
        "# Relay Context",
        "",
        f"_Updated: {now}_",
        f"_Turn: {state.get('turn_count', 0)} | Compactions: {state.get('compaction_count', 0)}_",
        "",
        "## Objective",
        "",
        ws.get("objective") or "_Not set._",
        "",
        "## Status",
        "",
        ws.get("status", "idle"),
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
    if working:
        lines.append("| ID | Kind | Path |")
        lines.append("|----|------|------|")
        for aid in working:
            art = artifacts.get(aid, {})
            lines.append(f"| {aid} | {art.get('kind', '?')} | {art.get('path', '?')} |")
    else:
        lines.append("_Empty._")

    lines += ["", "## Artifacts", ""]
    if artifacts:
        lines.append(f"{len(artifacts)} registered artifacts.")
    else:
        lines.append("_None._")

    lines.append("")
    (metadata_dir / "relay-context.md").write_text("\n".join(lines))
