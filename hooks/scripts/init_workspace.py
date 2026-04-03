"""Shared utility: ensures .agent-workspace/ exists in the given project root.

Every hook script imports this and calls ensure_workspace(cwd) to get the
workspace path. The directory structure is created on first use.
"""

import copy
import hashlib
import json
import traceback
from datetime import datetime
from pathlib import Path

WORKSPACE_DIR = ".agent-workspace"

COMPONENT_NAMES = (
    "post_tool_use",
    "pack",
    "pre_compact",
    "reload",
    "nudge",
    "extract_state",
)

DEFAULT_COST_MODEL = {
    "post_tool_use": 0.0020,
    "pack": 0.0080,
    "pre_compact": 0.0120,
    "reload": 0.0030,
    "nudge": 0.0015,
    "extract_state": 0.0250,
}

INITIAL_STATE = {
    "version": "1.0.0",
    "last_updated": None,
    "last_pack_turn": None,
    "last_semantic_update": None,
    "semantic_turn": 0,
    "workspace_hash": None,
    "workspace": {
        "objective": None,
        "hypothesis": None,
        "open_questions": [],
        "next_actions": [],
        "status": "idle",
    },
    "working_set": [],
    "artifacts": {},
    "recently_read": [],
    "git": None,
    "compaction_count": 0,
    "compaction_history": [],
    "turn_count": 0,
    "last_marker_turn": 0,
    "last_extraction_turn": 0,
    "metrics": {
        "component_invocations": {component: 0 for component in COMPONENT_NAMES},
        "last_cost_report": None,
        "extraction_attempts": 0,
        "extraction_runs": 0,
    },
    "config": {
        "cost_model": DEFAULT_COST_MODEL.copy(),
    },
}

EXEC_PACKET_TEMPLATE = """\
# Execution Packet

> Structured state that survives compaction. Read this after every context reload.

## Current Objective

_Not set._

## Active Hypothesis

_None._

## Open Questions

_None._

## Next Actions

_None._

## Working Set

| ID | Kind | Path | Tags |
|----|------|------|------|

## Recent Decisions

_None yet._

---

**Reminder:** Hooks auto-track file artifacts, but objective, next_actions,
open_questions, and hypothesis are YOUR responsibility. Update STATE.json
when goals change, phases shift, or compaction is near. Use `/relay sync`.

_Auto-updated by workspace hooks. Last pack: never._
"""

INDEX_TEMPLATE = """\
# Artifact Index

> Master registry of all artifacts produced during this session.

| ID | Kind | Path | Tags | Parent | Created |
|----|------|------|------|--------|---------|

---

_Auto-updated by workspace hooks._
"""

TASKLOG_TEMPLATE = """\
# Task Log

> Append-only log of completed actions per turn.

---
"""


def ensure_workspace(cwd: str) -> Path:
    """Create .agent-workspace/ in cwd if it doesn't exist. Returns the path."""
    ws = Path(cwd) / WORKSPACE_DIR
    if ws.exists():
        return ws

    ws.mkdir(parents=True, exist_ok=True)
    (ws / "artifacts").mkdir(exist_ok=True)
    (ws / "summaries").mkdir(exist_ok=True)
    (ws / "derived").mkdir(exist_ok=True)

    # Write initial files
    (ws / "STATE.json").write_text(json.dumps(INITIAL_STATE, indent=2) + "\n")
    (ws / "EXEC_PACKET.md").write_text(EXEC_PACKET_TEMPLATE)
    (ws / "INDEX.md").write_text(INDEX_TEMPLATE)
    (ws / "TASKLOG.md").write_text(TASKLOG_TEMPLATE)

    return ws


def load_state(ws: Path) -> dict:
    state_file = ws / "STATE.json"
    if state_file.exists():
        state = json.loads(state_file.read_text())
        ensure_state_shape(state)
        return state
    state = copy.deepcopy(INITIAL_STATE)
    ensure_state_shape(state)
    return state


def save_state(ws: Path, state: dict):
    ensure_state_shape(state)
    state["last_updated"] = datetime.now().isoformat()
    (ws / "STATE.json").write_text(json.dumps(state, indent=2) + "\n")


def hash_workspace(state: dict) -> str:
    """Deterministic hash of workspace semantic fields."""
    ws = state.get("workspace", {})
    canonical = json.dumps(ws, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def read_hook_stdin() -> dict:
    """Read the JSON blob that Claude Code pipes to every hook on stdin."""
    try:
        return json.load(__import__("sys").stdin)
    except (json.JSONDecodeError, EOFError):
        return {}


CONFIG_DEFAULTS = {
    "stale_session_threshold": 5,
    "staleness_mild": 6,
    "staleness_loud": 16,
    "sync_reminder_interval": 8,
    "compaction_warn_buffer": 15,
    "compaction_urgent_buffer": 5,
    "compaction_fresh_threshold": 3,
    "extraction_interval": 5,
    "max_recently_read": 20,
}


def default_component_invocations() -> dict:
    return {component: 0 for component in COMPONENT_NAMES}


def ensure_state_shape(state: dict):
    """Backfill newly introduced fields for older STATE.json files."""
    if not isinstance(state.get("metrics"), dict):
        state["metrics"] = {}
    metrics = state["metrics"]
    existing = metrics.get("component_invocations", {})
    merged_invocations = default_component_invocations()
    if isinstance(existing, dict):
        for name, value in existing.items():
            if name in merged_invocations:
                try:
                    merged_invocations[name] = max(0, int(value))
                except (TypeError, ValueError):
                    merged_invocations[name] = 0
    metrics["component_invocations"] = merged_invocations
    metrics.setdefault("last_cost_report", None)
    metrics.setdefault("extraction_attempts", 0)
    metrics.setdefault("extraction_runs", 0)

    if not isinstance(state.get("config"), dict):
        state["config"] = {}
    state["config"].setdefault("cost_model", {})


def increment_component_invocation(state: dict, component: str, amount: int = 1):
    """Increment invocation counter for a known component."""
    ensure_state_shape(state)
    if component not in COMPONENT_NAMES:
        return
    metrics = state["metrics"]
    current = metrics["component_invocations"].get(component, 0)
    try:
        delta = max(0, int(amount))
    except (TypeError, ValueError):
        delta = 0
    metrics["component_invocations"][component] = current + delta


def get_cost_model(state: dict) -> dict:
    """Return cost model with user overrides merged over defaults."""
    ensure_state_shape(state)
    overrides = state.get("config", {}).get("cost_model", {})
    model = DEFAULT_COST_MODEL.copy()
    if not isinstance(overrides, dict):
        return model
    for component, default_value in DEFAULT_COST_MODEL.items():
        raw = overrides.get(component, default_value)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = float(default_value)
        model[component] = max(0.0, value)
    return model


def get_config(state: dict) -> dict:
    """Return config with user overrides merged over defaults.

    Users can set overrides in STATE.json under the "config" key, e.g.:
        {"config": {"stale_session_threshold": 10}}
    """
    overrides = state.get("config", {})
    merged = {**CONFIG_DEFAULTS, **overrides}
    return merged


MAX_ERROR_LOG_ENTRIES = 50


def log_error(ws: Path, hook_name: str, exc: Exception):
    """Append an error entry to errors.log, capping at MAX_ERROR_LOG_ENTRIES."""
    try:
        log_file = ws / "errors.log"
        now = datetime.now().isoformat()
        tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        entry = f"[{now}] {hook_name}: {exc}\n{tb}\n"

        # Append
        with open(log_file, "a") as f:
            f.write(entry)

        # Prune if too long
        if log_file.exists():
            content = log_file.read_text()
            # Each entry starts with [datetime]
            entries = content.split("\n[")
            if len(entries) > MAX_ERROR_LOG_ENTRIES:
                kept = entries[-MAX_ERROR_LOG_ENTRIES:]
                # Re-add leading [ to all but possibly empty first
                pruned = "\n[".join([""] + kept).lstrip("\n")
                log_file.write_text(pruned)
    except Exception:
        pass  # log_error itself must never raise
