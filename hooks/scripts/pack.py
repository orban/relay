#!/usr/bin/env python3
"""Stop/SubagentStop hook: PACK step at end of each turn.

Updates:
  - INDEX.md from current artifacts in STATE.json
  - EXEC_PACKET.md from current workspace state
  - Appends a turn entry to TASKLOG.md
  - Increments turn_count
"""

import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from init_workspace import (
    ensure_workspace,
    load_state,
    read_hook_stdin,
    hash_workspace,
    get_config,
    ensure_state_schema,
    record_component_invocation,
)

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


STALENESS_MILD = 6    # kept for test imports
STALENESS_LOUD = 16   # kept for test imports


def build_sync_reminder(state: dict) -> str | None:
    """Return a sync reminder string if staleness hits an interval boundary, else None."""
    cfg = get_config(state)
    interval = cfg["sync_reminder_interval"]
    current_turn = state.get("turn_count", 0)
    semantic_turn = state.get("semantic_turn", 0)
    turns_stale = max(0, current_turn - semantic_turn)
    if turns_stale < interval:
        return None
    if turns_stale % interval != 0:
        return None
    return (
        f"Relay: workspace state is {turns_stale} turns stale. "
        "Run /relay sync to update objective, next_actions, and open_questions."
    )


DEFAULT_COMPACTION_TURN = 80
MAX_COMPACTION_HISTORY = 10


def _to_int(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_float(value: object, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def normalize_component_invocations(state: dict) -> dict[str, int]:
    """Return sanitized invocation counts for all configured cost components."""
    ensure_state_schema(state)
    cfg = get_config(state)
    known_components = set(cfg.get("cost_model", {}).keys())
    raw = state.get("metrics", {}).get("component_invocations", {})
    if isinstance(raw, dict):
        known_components.update(raw.keys())

    normalized = {}
    for component in sorted(known_components):
        count = _to_int(raw.get(component, 0) if isinstance(raw, dict) else 0, 0)
        normalized[component] = max(0, count)
    return normalized


def resolve_cost_model(state: dict) -> dict[str, float]:
    """Resolve cost rates with defaults and sanitize malformed values."""
    cfg = get_config(state)
    model = cfg.get("cost_model", {})
    if not isinstance(model, dict):
        model = {}

    resolved = {}
    for component in sorted(model.keys()):
        resolved[component] = max(0.0, _to_float(model.get(component), 0.0))
    return resolved


def estimate_costs(state: dict, generated_at: str | None = None) -> dict:
    """Compute deterministic per-component cost attribution report."""
    invocations = normalize_component_invocations(state)
    cost_model = resolve_cost_model(state)

    components = []
    total = 0.0
    for component in sorted(cost_model.keys()):
        count = invocations.get(component, 0)
        unit_cost = cost_model.get(component, 0.0)
        subtotal = count * unit_cost
        total += subtotal
        components.append(
            {
                "component": component,
                "invocations": count,
                "unit_cost": round(unit_cost, 6),
                "subtotal": round(subtotal, 6),
            }
        )

    metrics = state.get("metrics", {})
    return {
        "generated_at": generated_at or datetime.now().isoformat(),
        "assumptions": "Modeled per-invocation estimates; not measured billing data.",
        "currency": "estimated_units",
        "components": components,
        "total_estimated_cost": round(total, 6),
        "counters": {
            "extract_state_attempts": max(0, _to_int(metrics.get("extract_state_attempts"), 0)),
            "extract_state_runs": max(0, _to_int(metrics.get("extract_state_runs"), 0)),
        },
    }


def render_cost_report(report: dict) -> str:
    """Render a compact markdown table for `/relay costs` output."""
    lines = [
        "### Relay Cost Attribution (Estimated)",
        "",
        "| Component | Invocations | Unit Cost | Subtotal |",
        "|---|---:|---:|---:|",
    ]
    for row in report.get("components", []):
        lines.append(
            f"| `{row.get('component', '?')}` | {row.get('invocations', 0)} "
            f"| {row.get('unit_cost', 0.0):.6f} | {row.get('subtotal', 0.0):.6f} |"
        )
    lines.extend(
        [
            "",
            f"**Total estimated cost:** {report.get('total_estimated_cost', 0.0):.6f} {report.get('currency', 'estimated_units')}",
            f"Extraction attempts/runs: {report.get('counters', {}).get('extract_state_attempts', 0)}/{report.get('counters', {}).get('extract_state_runs', 0)}",
            f"Assumption: {report.get('assumptions', '')}",
        ]
    )
    return "\n".join(lines)


def predict_next_compaction(history: list[int]) -> int:
    """Predict the next compaction turn from history of absolute turn numbers.

    Computes average interval between compactions, then adds that interval
    to the most recent compaction turn to predict the next one.
    """
    if not history:
        return DEFAULT_COMPACTION_TURN
    sorted_h = sorted(history)
    # Compute intervals: from 0 to first compaction, then between each pair
    intervals = [sorted_h[0]]
    for i in range(1, len(sorted_h)):
        intervals.append(sorted_h[i] - sorted_h[i - 1])
    avg_interval = int(sum(intervals) / len(intervals))
    return sorted_h[-1] + max(avg_interval, 10)  # floor of 10 turns


def compaction_warning(state: dict) -> str | None:
    """Return a compaction warning if approaching predicted compaction, else None.

    Suppressed when state was recently synced (staleness <= compaction_fresh_threshold).
    """
    cfg = get_config(state)
    turns_stale = max(0, state.get("turn_count", 0) - state.get("semantic_turn", 0))
    if turns_stale <= cfg["compaction_fresh_threshold"]:
        return None

    history = state.get("compaction_history", [])
    predicted = predict_next_compaction(history)
    current = state.get("turn_count", 0)
    remaining = predicted - current

    if remaining <= cfg["compaction_urgent_buffer"]:
        return (
            f"Relay: compaction imminent (~{max(0, remaining)} turns). "
            "Run /relay sync NOW to preserve workspace state."
        )
    if remaining <= cfg["compaction_warn_buffer"]:
        return (
            f"Relay: compaction approaching (~{remaining} turns). "
            "Consider running /relay sync to update workspace state."
        )
    return None


AUTO_OBJECTIVE_MAX_TURN = 3


def infer_objective(state: dict, hook_data: dict) -> bool:
    """Set a draft objective from assistant message if none exists. Returns True if set."""
    wk = state.get("workspace", {})
    if wk.get("objective") is not None:
        return False
    if state.get("turn_count", 0) > AUTO_OBJECTIVE_MAX_TURN:
        return False

    last_msg = hook_data.get("last_assistant_message", "")
    if not last_msg:
        return False

    # Find first substantive line
    for line in last_msg.strip().split("\n"):
        line = line.strip()
        # Skip empty, markdown headers, table rows, short lines
        if not line or line.startswith("#") or line.startswith("|") or len(line) < 10:
            continue
        # Found a substantive line — use it as draft objective
        draft = line[:120]
        if len(line) > 120:
            draft += "..."
        wk["objective"] = f"[auto] {draft}"

        # Reset staleness since we just updated semantic state
        state["workspace_hash"] = hash_workspace(state)
        state["semantic_turn"] = state.get("turn_count", 0)
        return True

    return False


def staleness_warning(state: dict) -> list[str]:
    """Generate dynamic staleness warnings based on turns since last semantic update."""
    current_turn = state.get("turn_count", 0)
    semantic_turn = state.get("semantic_turn", 0)
    turns_stale = max(0, current_turn - semantic_turn)
    wk = state.get("workspace", {})
    has_artifacts = len(state.get("artifacts", {})) > 0

    lines = []

    # Special case: artifacts exist but no objective set
    if has_artifacts and not wk.get("objective"):
        lines.append(
            f"**WARNING:** {len(state['artifacts'])} artifacts tracked but no objective set. "
            "Run `/relay sync` or `/relay objective <goal>`."
        )

    if turns_stale >= STALENESS_LOUD:
        lines.append(
            f"**WARNING: Workspace state is {turns_stale} turns stale.** "
            "Objective, next_actions, and open_questions may not reflect reality. "
            "Run `/relay sync` now."
        )
    elif turns_stale >= STALENESS_MILD:
        lines.append(
            f"**Note:** Workspace state last updated {turns_stale} turns ago. "
            "Consider running `/relay sync` to keep it current."
        )
    else:
        lines.append(
            "Hooks auto-track file artifacts, but objective, next_actions, "
            "open_questions, and hypothesis are YOUR responsibility. "
            "Update STATE.json when goals change, phases shift, or compaction is near."
        )

    return lines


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

    # Recently read files (compact list, paths only)
    recently_read = state.get("recently_read", [])
    if recently_read:
        lines += ["", "## Recently Read", ""]
        for entry in recently_read:
            lines.append(f"- `{entry.get('path', '?')}`")

    # Git context (one-liner + dirty files)
    git_ctx = state.get("git")
    if git_ctx:
        lines += ["", "## Git Context", ""]
        lines.append(f"- **Branch:** `{git_ctx.get('branch', '?')}`")
        dirty = git_ctx.get("dirty_artifacts", [])
        if dirty:
            lines.append(f"- **Uncommitted:** {', '.join(f'`{p}`' for p in dirty)}")

    lines += [
        "",
        "## Recent Decisions",
        "",
        "_See TASKLOG.md for history._",
        "",
        "---",
        "",
    ]
    lines += staleness_warning(state)
    lines += [
        "",
        f"_Auto-updated by workspace hooks. Last pack: {now}._",
        "",
    ]
    (ws / "EXEC_PACKET.md").write_text("\n".join(lines))


MAX_TASKLOG_TURNS = 50


def cleanup_stale_artifacts(cwd: str, state: dict) -> bool:
    """Remove artifacts whose files no longer exist on disk. Returns True if any removed."""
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
    return len(stale) > 0


def append_tasklog(ws: Path, state: dict, hook_data: dict):
    """Append a turn summary to TASKLOG.md, pruning old entries beyond the cap."""
    turn = state.get("turn_count", 0)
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

    semantic_turn = state.get("semantic_turn", 0)
    turns_stale = max(0, turn - semantic_turn)

    entry = [
        f"\n## Turn {turn} — {now}",
        "",
        f"- **Status:** {wk.get('status', 'unknown')}",
        f"- **Artifacts:** {n_artifacts} total, {n_working} in working set",
        f"- **Semantic staleness:** {turns_stale} turns",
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


def capture_git_context(cwd: str, state: dict) -> dict | None:
    """Capture git branch and dirty working-set files. Returns None on failure."""
    try:
        # Get current branch
        result = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=3,
        )
        if result.returncode != 0:
            return None
        branch = result.stdout.strip()
        if not branch:
            return None

        # Check which working-set artifact paths are dirty
        artifacts = state.get("artifacts", {})
        working = state.get("working_set", [])
        paths = []
        for aid in working:
            art = artifacts.get(aid, {})
            p = art.get("path")
            if p:
                paths.append(p)

        dirty = []
        if paths:
            result = subprocess.run(
                ["git", "diff", "--name-only", "--"] + paths,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=3,
            )
            if result.returncode == 0 and result.stdout.strip():
                dirty = result.stdout.strip().split("\n")

        return {
            "branch": branch,
            "dirty_artifacts": dirty,
            "captured_at": datetime.now().isoformat(),
        }
    except (subprocess.TimeoutExpired, OSError, FileNotFoundError):
        return None


MARKER_RE = re.compile(r"<!--\s*relay:(\w+)\s+(.*?)\s*-->")


def parse_markers(message: str) -> dict:
    """Extract relay markers from assistant message."""
    if not message:
        return {}
    result = {}
    nexts = []
    questions = []
    for match in MARKER_RE.finditer(message):
        field, value = match.group(1), match.group(2).strip()
        if not value and field != "done":
            continue
        if field == "next":
            nexts.append(value)
        elif field == "question":
            questions.append(value)
        elif field == "done":
            result["status"] = "idle"
            result["next_actions"] = []
        elif field in ("objective", "hypothesis"):
            result[field] = f"[auto] {value}"
    if nexts:
        result["next_actions"] = [f"[auto] {n}" for n in nexts]
    if questions:
        result["open_questions"] = [f"[auto] {q}" for q in questions]
    return result


def apply_markers(state: dict, markers: dict) -> bool:
    """Apply parsed markers to workspace state. Returns True if any applied."""
    if not markers:
        return False
    wk = state.setdefault("workspace", {})
    for field in ("objective", "hypothesis"):
        if field in markers:
            wk[field] = markers[field]
    if "next_actions" in markers:
        wk["next_actions"] = markers["next_actions"]
    if "open_questions" in markers:
        wk["open_questions"] = markers["open_questions"]
    if "status" in markers:
        wk["status"] = markers["status"]
    return True


SUGGESTION_TTL_TURNS = 3


def check_pending_suggestions(ws: Path, state: dict) -> str | None:
    """Auto-apply pending LLM suggestions and return a summary, or None."""
    suggestions_file = ws / "derived" / "pending_suggestions.json"
    if not suggestions_file.exists():
        return None

    try:
        suggestions = json.loads(suggestions_file.read_text())
    except (json.JSONDecodeError, OSError):
        suggestions_file.unlink(missing_ok=True)
        return None

    suggested_turn = suggestions.get("turn", 0)
    current_turn = state.get("turn_count", 0)

    if current_turn - suggested_turn > SUGGESTION_TTL_TURNS:
        suggestions_file.unlink(missing_ok=True)
        return None

    # Collect non-null fields
    fields = []
    for field in ("objective", "next_actions", "open_questions", "hypothesis", "status"):
        if field in suggestions and suggestions[field] is not None:
            fields.append(field)

    if not fields:
        suggestions_file.unlink(missing_ok=True)
        return None

    # Auto-apply suggestions to workspace state
    wk = state.setdefault("workspace", {})
    prefix = "[auto] "
    applied = []

    for field in fields:
        value = suggestions[field]
        if field in ("next_actions", "open_questions"):
            if not isinstance(value, list):
                continue
            wk[field] = [f"{prefix}{str(item)}" if not str(item).startswith(prefix) else str(item)
                         for item in value if item is not None]
        elif field == "status":
            if isinstance(value, str):
                wk[field] = value
            else:
                continue
        else:
            if not isinstance(value, str):
                continue
            wk[field] = f"{prefix}{value}" if not value.startswith(prefix) else value
        applied.append(field)

    if not applied:
        suggestions_file.unlink(missing_ok=True)
        return None

    # Reset staleness and clean up
    state["workspace_hash"] = hash_workspace(state)
    state["semantic_turn"] = current_turn
    suggestions_file.unlink(missing_ok=True)

    return f"Relay: auto-applied suggestions from turn {suggested_turn} ({', '.join(applied)})."


def spawn_extraction(ws: Path, state: dict, hook_data: dict):
    """Spawn background extraction process if conditions are met."""
    ensure_state_schema(state)
    current_turn = state.get("turn_count", 0)
    last_extraction = state.get("last_extraction_turn", 0)

    cfg = get_config(state)
    if current_turn - last_extraction < cfg["extraction_interval"]:
        return

    message = hook_data.get("last_assistant_message", "")
    if not message:
        return

    # Write context for the background process
    context = {
        "message": message,
        "workspace": state.get("workspace", {}),
    }
    context_file = ws / "derived" / "extraction_context.json"
    output_file = ws / "derived" / "pending_suggestions.json"
    metrics = state.setdefault("metrics", {})
    metrics["extract_state_attempts"] = _to_int(metrics.get("extract_state_attempts"), 0) + 1

    try:
        context_file.write_text(json.dumps(context, indent=2))
        extractor = Path(__file__).parent / "extract_state.py"
        subprocess.Popen(
            ["python3", str(extractor), str(context_file), str(output_file), str(current_turn)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        state["last_extraction_turn"] = current_turn
        metrics["extract_state_runs"] = _to_int(metrics.get("extract_state_runs"), 0) + 1
        record_component_invocation(state, "extract_state")
    except (OSError, FileNotFoundError):
        pass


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

        # Detect semantic state changes via workspace hash (must run BEFORE
        # skip check — agent may have edited STATE.json directly, which
        # doesn't trigger post_tool_use and therefore doesn't bump last_updated)
        current_hash = hash_workspace(state)
        stored_hash = state.get("workspace_hash")
        workspace_changed = (stored_hash is None) or (current_hash != stored_hash)

        # Remove stale artifacts before skip check — files can be deleted
        # outside Write/Edit (git checkout, manual rm), and the skip guard
        # wouldn't detect that since last_updated isn't bumped.
        artifacts_cleaned = cleanup_stale_artifacts(cwd, state)

        # Skip if nothing changed since last pack AND workspace unchanged
        # AND no stale artifacts were cleaned up.
        # Note: last_updated and last_pack_turn are set to the same value at
        # the end of each pack (see below), so this check only passes when
        # another hook (post_tool_use, pre_compact) called save_state() in between.
        # NEVER skip on main Stop events — the assistant message may contain
        # relay markers even when no file operations occurred.
        is_main_stop = hook_data.get("hook_event_name") != "SubagentStop"
        if not is_main_stop and not workspace_changed and not artifacts_cleaned:
            if state.get("last_updated") and state.get("last_pack_turn"):
                if state["last_updated"] <= state["last_pack_turn"]:
                    sys.exit(0)

        # Increment only after skip checks to avoid unpersisted counts on early exit.
        record_component_invocation(state, "pack")

        # Update semantic tracking
        if workspace_changed:
            state["last_semantic_update"] = datetime.now().isoformat()
            state["semantic_turn"] = state.get("turn_count", 0) + 1
            state["workspace_hash"] = current_hash

        # Bump turn count before building derived files so staleness calc is current
        state["turn_count"] = state.get("turn_count", 0) + 1

        # Parse and apply structured markers from assistant message.
        # Only from Stop events — SubagentStop carries the subagent's message,
        # which won't contain markers from the main conversation.
        markers = {}
        markers_applied = False
        if is_main_stop:
            last_msg = hook_data.get("last_assistant_message", "")
            markers = parse_markers(last_msg)
            markers_applied = apply_markers(state, markers)
            if markers_applied:
                state["last_marker_turn"] = state["turn_count"]
                state["workspace_hash"] = hash_workspace(state)
                state["semantic_turn"] = state["turn_count"]

        # Auto-infer objective from early assistant messages (only if no markers set it)
        if is_main_stop and "objective" not in markers:
            infer_objective(state, hook_data)

        # Capture git branch and dirty working-set files
        git_ctx = capture_git_context(cwd, state)
        if git_ctx is not None:
            state["git"] = git_ctx

        rebuild_index(ws, state)
        rebuild_exec_packet(ws, state)
        append_tasklog(ws, state, hook_data)

        # Emit notifications — Stop hook only supports decision/reason,
        # NOT hookSpecificOutput.additionalContext.
        # Use decision:"block" for critical warnings (compaction imminent)
        # to prevent the agent from stopping without syncing.
        # Lighter notifications (sync reminder, suggestions) are written
        # to derived/notifications.txt for SessionStart to pick up.
        notifications = []

        # Skip auto-apply when markers were already applied this turn —
        # markers are from the current message (explicit intent), suggestions
        # are from a previous turn's async extraction (stale by definition).
        if not markers_applied:
            suggestion_note = check_pending_suggestions(ws, state)
            if suggestion_note:
                notifications.append(suggestion_note)

        reminder = build_sync_reminder(state)
        if reminder:
            notifications.append(reminder)

        comp_warn = compaction_warning(state)

        # Write non-critical notifications for SessionStart/nudge to surface
        if notifications:
            notif_path = Path(ws) / "derived" / "notifications.txt"
            notif_path.parent.mkdir(parents=True, exist_ok=True)
            notif_path.write_text(" | ".join(notifications))

        # Block stop only for critical compaction warnings (main Stop only)
        if comp_warn and is_main_stop:
            output = {
                "decision": "block",
                "reason": comp_warn,
            }
            print(json.dumps(output))

        # Spawn async LLM extraction if no markers found this turn (main Stop only)
        if is_main_stop and not markers_applied:
            spawn_extraction(ws, state, hook_data)

        state.setdefault("metrics", {})["last_cost_report"] = estimate_costs(state)

        # Set last_updated and last_pack_turn to the SAME timestamp so the
        # skip guard works: next turn, if post_tool_use doesn't fire (bumping
        # last_updated ahead), last_updated == last_pack_turn → skip.
        now = datetime.now().isoformat()
        state["last_updated"] = now
        state["last_pack_turn"] = now
        (ws / "STATE.json").write_text(json.dumps(state, indent=2) + "\n")

        if detect_entire(cwd):
            session_id = hook_data.get("session_id", "")
            write_relay_context(cwd, session_id, state)
    except Exception as exc:
        try:
            from init_workspace import log_error
            log_error(Path(cwd) / ".agent-workspace", "pack", exc)
        except Exception:
            pass

    sys.exit(0)


if __name__ == "__main__":
    main()
