#!/usr/bin/env python3
"""Verify relay state at stress test checkpoints.

Reads .agent-workspace/STATE.json and checks that relay maintained
state integrity through compaction events. Run this at each phase
boundary to confirm state survived.

Usage:
    python3 tests/stress/verify_state.py <target_dir> [--phase N]
"""

import json
import sys
from pathlib import Path


def load_state(target: Path) -> dict | None:
    state_file = target / ".agent-workspace" / "STATE.json"
    if not state_file.exists():
        return None
    return json.loads(state_file.read_text())


def check_workspace_exists(target: Path) -> list[str]:
    """Check that .agent-workspace/ has the expected structure."""
    ws = target / ".agent-workspace"
    issues = []
    if not ws.exists():
        issues.append("FATAL: .agent-workspace/ does not exist")
        return issues

    expected_files = [
        "STATE.json",
        "EXEC_PACKET.md",
        "INDEX.md",
        "TASKLOG.md",
    ]
    for f in expected_files:
        if not (ws / f).exists():
            issues.append(f"MISSING: {f}")

    expected_dirs = ["artifacts", "summaries", "derived"]
    for d in expected_dirs:
        if not (ws / d).exists():
            issues.append(f"MISSING DIR: {d}/")

    return issues


def check_state_basics(state: dict) -> list[str]:
    """Check STATE.json has valid structure."""
    issues = []
    required_keys = [
        "version", "turn_count", "workspace", "artifacts",
        "working_set", "compaction_count",
    ]
    for key in required_keys:
        if key not in state:
            issues.append(f"MISSING KEY: {key}")

    wk = state.get("workspace", {})
    for field in ["objective", "status", "next_actions", "open_questions"]:
        if field not in wk:
            issues.append(f"MISSING WORKSPACE FIELD: {field}")

    return issues


def check_phase_1(state: dict) -> list[str]:
    """Phase 1: initial setup. Expect objective set, artifacts registered."""
    issues = []
    wk = state.get("workspace", {})

    if not wk.get("objective"):
        issues.append("PHASE 1: objective not set")

    artifacts = state.get("artifacts", {})
    if len(artifacts) < 5:
        issues.append(f"PHASE 1: only {len(artifacts)} artifacts (expected 5+)")

    if state.get("turn_count", 0) < 1:
        issues.append("PHASE 1: turn_count is 0")

    return issues


def check_phase_2(state: dict) -> list[str]:
    """Phase 2: post first compaction. State should have survived."""
    issues = []
    wk = state.get("workspace", {})

    if not wk.get("objective"):
        issues.append("PHASE 2: objective lost after compaction")

    if state.get("compaction_count", 0) < 1:
        issues.append("PHASE 2: compaction_count is still 0 (expected 1+)")

    # RELOAD.md should exist
    reload_path = Path(sys.argv[1]) / ".agent-workspace" / "derived" / "RELOAD.md"
    if not reload_path.exists():
        issues.append("PHASE 2: derived/RELOAD.md missing")

    return issues


def check_phase_3(state: dict) -> list[str]:
    """Phase 3: heavy refactoring. Many artifacts, state still coherent."""
    issues = []
    wk = state.get("workspace", {})

    if not wk.get("objective"):
        issues.append("PHASE 3: objective lost")

    artifacts = state.get("artifacts", {})
    if len(artifacts) < 10:
        issues.append(f"PHASE 3: only {len(artifacts)} artifacts (expected 10+)")

    working_set = state.get("working_set", [])
    if len(working_set) == 0:
        issues.append("PHASE 3: working set is empty")
    if len(working_set) > 10:
        issues.append(f"PHASE 3: working set has {len(working_set)} entries (should cap at 10)")

    return issues


def check_phase_4(state: dict) -> list[str]:
    """Phase 4: multiple compactions survived. History tracking works."""
    issues = []

    if state.get("compaction_count", 0) < 2:
        issues.append(f"PHASE 4: only {state.get('compaction_count', 0)} compactions (expected 2+)")

    history = state.get("compaction_history", [])
    if len(history) < 2:
        issues.append(f"PHASE 4: compaction_history has {len(history)} entries (expected 2+)")

    # TASKLOG should have entries
    tasklog = Path(sys.argv[1]) / ".agent-workspace" / "TASKLOG.md"
    if tasklog.exists():
        lines = tasklog.read_text().splitlines()
        turn_entries = [l for l in lines if l.startswith("## Turn")]
        if len(turn_entries) < 5:
            issues.append(f"PHASE 4: TASKLOG only has {len(turn_entries)} turn entries")

    return issues


def check_phase_5(state: dict) -> list[str]:
    """Phase 5: final state. Everything should be coherent and complete."""
    issues = []
    wk = state.get("workspace", {})

    if not wk.get("objective"):
        issues.append("PHASE 5: no objective at end")

    if wk.get("status") not in ("idle", "completed"):
        issues.append(f"PHASE 5: unexpected final status: {wk.get('status')}")

    # Check staleness isn't extreme
    turn = state.get("turn_count", 0)
    semantic = state.get("semantic_turn", 0)
    staleness = turn - semantic
    if staleness > 20:
        issues.append(f"PHASE 5: staleness is {staleness} turns (very stale)")

    return issues


PHASE_CHECKS = {
    1: check_phase_1,
    2: check_phase_2,
    3: check_phase_3,
    4: check_phase_4,
    5: check_phase_5,
}


def main():
    if len(sys.argv) < 2:
        print("usage: verify_state.py <target_dir> [--phase N]")
        sys.exit(1)

    target = Path(sys.argv[1])
    phase = None
    if "--phase" in sys.argv:
        idx = sys.argv.index("--phase")
        phase = int(sys.argv[idx + 1])

    all_issues = []

    # Always check structure
    structure_issues = check_workspace_exists(target)
    if structure_issues:
        all_issues.extend(structure_issues)
        for issue in all_issues:
            print(f"  FAIL: {issue}")
        sys.exit(1)

    state = load_state(target)
    if state is None:
        print("  FAIL: could not load STATE.json")
        sys.exit(1)

    # Always check basics
    all_issues.extend(check_state_basics(state))

    # Run phase-specific checks
    if phase and phase in PHASE_CHECKS:
        all_issues.extend(PHASE_CHECKS[phase](state))
    elif phase is None:
        # Run all phases up to what the data supports
        for _p, check in sorted(PHASE_CHECKS.items()):
            all_issues.extend(check(state))

    # Report
    if all_issues:
        print(f"VERIFY: {len(all_issues)} issues found")
        for issue in all_issues:
            print(f"  FAIL: {issue}")
        sys.exit(1)
    else:
        wk = state.get("workspace", {})
        print(f"VERIFY: OK (phase {phase or 'all'})")
        print(f"  turns: {state.get('turn_count', 0)}")
        print(f"  compactions: {state.get('compaction_count', 0)}")
        print(f"  artifacts: {len(state.get('artifacts', {}))}")
        print(f"  working set: {len(state.get('working_set', []))}")
        print(f"  objective: {wk.get('objective', 'not set')}")
        print(f"  status: {wk.get('status', '?')}")
        sys.exit(0)


if __name__ == "__main__":
    main()
