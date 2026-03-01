# Guardrails Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Reduce sync friction and enrich reload context so agents maintain semantic state and recover effectively after compaction.

**Architecture:** All changes are to existing Python hook scripts and one shared utility module. No new hooks, no new dependencies. The Stop hook gains periodic `hookSpecificOutput` emission. PreCompact gains tasklog excerpts, file snapshots, and a staleness flag. The reload hook gains directive instructions. A shared `log_error` utility replaces bare `except: pass` blocks.

**Tech Stack:** Python 3, pytest, Claude Code hook protocol (JSON stdin/stdout)

---

### Task 1: Stop hook periodic sync reminder

**Files:**
- Modify: `hooks/scripts/pack.py:237-303` (main function)
- Test: `hooks/scripts/test_hooks.py`

**Step 1: Write the failing test**

Add to `hooks/scripts/test_hooks.py`:

```python
from pack import build_sync_reminder

class TestBuildSyncReminder:
    def test_no_reminder_when_fresh(self, state):
        state["turn_count"] = 3
        state["semantic_turn"] = 2
        result = build_sync_reminder(state)
        assert result is None

    def test_no_reminder_below_interval(self, state):
        state["turn_count"] = 7
        state["semantic_turn"] = 1
        result = build_sync_reminder(state)
        assert result is None

    def test_reminder_at_interval(self, state):
        state["turn_count"] = 8
        state["semantic_turn"] = 0
        result = build_sync_reminder(state)
        assert result is not None
        assert "8 turns stale" in result
        assert "/relay sync" in result

    def test_reminder_at_multiple_of_interval(self, state):
        state["turn_count"] = 16
        state["semantic_turn"] = 0
        result = build_sync_reminder(state)
        assert result is not None

    def test_no_reminder_between_intervals(self, state):
        state["turn_count"] = 10
        state["semantic_turn"] = 0
        result = build_sync_reminder(state)
        assert result is None
```

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest hooks/scripts/test_hooks.py::TestBuildSyncReminder -v`
Expected: FAIL with "cannot import name 'build_sync_reminder'"

**Step 3: Write minimal implementation**

In `hooks/scripts/pack.py`, add after `STALENESS_LOUD = 16`:

```python
SYNC_REMINDER_INTERVAL = 8  # emit hookSpecificOutput every N turns of staleness


def build_sync_reminder(state: dict) -> str | None:
    """Return a sync reminder string if staleness hits an interval boundary, else None."""
    current_turn = state.get("turn_count", 0)
    semantic_turn = state.get("semantic_turn", 0)
    turns_stale = max(0, current_turn - semantic_turn)
    if turns_stale < SYNC_REMINDER_INTERVAL:
        return None
    if turns_stale % SYNC_REMINDER_INTERVAL != 0:
        return None
    return (
        f"Relay: workspace state is {turns_stale} turns stale. "
        "Run /relay sync to update objective, next_actions, and open_questions."
    )
```

In `pack.py` `main()`, after `append_tasklog(ws, state, hook_data)` and before the timestamp assignment, add:

```python
        reminder = build_sync_reminder(state)
        if reminder:
            output = {
                "hookSpecificOutput": {
                    "hookEventName": "Stop",
                    "additionalContext": reminder,
                }
            }
            print(json.dumps(output))
```

**Step 4: Run test to verify it passes**

Run: `python3 -m pytest hooks/scripts/test_hooks.py::TestBuildSyncReminder -v`
Expected: PASS (5 tests)

**Step 5: Run full suite**

Run: `python3 -m pytest hooks/scripts/test_hooks.py -v`
Expected: All 39 tests pass

**Step 6: Commit**

```bash
git add hooks/scripts/pack.py hooks/scripts/test_hooks.py
git commit -m "add periodic sync reminder via hookSpecificOutput in Stop hook"
```

---

### Task 2: Tasklog excerpt in RELOAD.md

**Files:**
- Modify: `hooks/scripts/pre_compact.py:34-102` (build_reload_snippet)
- Test: `hooks/scripts/test_hooks.py`

**Step 1: Write the failing test**

Add to `hooks/scripts/test_hooks.py`:

```python
from pre_compact import extract_recent_tasklog

class TestExtractRecentTasklog:
    def test_empty_tasklog(self, workspace):
        result = extract_recent_tasklog(workspace)
        assert result == ""

    def test_extracts_last_entries(self, workspace):
        tasklog = workspace / "TASKLOG.md"
        entries = ["# Task Log\n\n---\n"]
        for i in range(10):
            entries.append(f"\n## Turn {i} — 2026-02-28\n\n- entry {i}\n")
        tasklog.write_text("".join(entries))

        result = extract_recent_tasklog(workspace, max_entries=5)
        assert "Turn 9" in result
        assert "Turn 5" in result
        assert "Turn 4" not in result

    def test_fewer_than_max(self, workspace):
        tasklog = workspace / "TASKLOG.md"
        tasklog.write_text("# Task Log\n\n---\n\n## Turn 1 — 2026-02-28\n\n- only one\n")

        result = extract_recent_tasklog(workspace, max_entries=5)
        assert "Turn 1" in result
        assert "only one" in result


class TestBuildReloadSnippetWithHistory:
    def test_includes_recent_history_section(self, workspace, state):
        tasklog = workspace / "TASKLOG.md"
        entries = ["# Task Log\n\n---\n"]
        for i in range(3):
            entries.append(f"\n## Turn {i} — 2026-02-28\n\n- did thing {i}\n")
        tasklog.write_text("".join(entries))

        snippet = build_reload_snippet(state, ws=workspace)
        assert "## Recent History" in snippet
        assert "Turn 2" in snippet
```

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest hooks/scripts/test_hooks.py::TestExtractRecentTasklog -v`
Expected: FAIL with "cannot import name 'extract_recent_tasklog'"

**Step 3: Write minimal implementation**

In `hooks/scripts/pre_compact.py`, add after the imports:

```python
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
```

Update `build_reload_snippet` signature to accept optional `ws` parameter:

```python
def build_reload_snippet(state: dict, ws: Path | None = None) -> str:
```

Before the `## Instructions` section, insert:

```python
    # Add recent history if workspace path provided
    if ws is not None:
        history = extract_recent_tasklog(ws)
        if history:
            lines += ["", "## Recent History", "", history]
```

**Step 4: Run test to verify it passes**

Run: `python3 -m pytest hooks/scripts/test_hooks.py::TestExtractRecentTasklog hooks/scripts/test_hooks.py::TestBuildReloadSnippetWithHistory -v`
Expected: PASS (4 tests)

**Step 5: Update main() to pass ws to build_reload_snippet**

In `pre_compact.py` `main()`, change:

```python
        reload_content = build_reload_snippet(state)
```

to:

```python
        reload_content = build_reload_snippet(state, ws=ws)
```

**Step 6: Run full suite**

Run: `python3 -m pytest hooks/scripts/test_hooks.py -v`
Expected: All tests pass (existing `TestBuildReloadSnippet` tests still pass since `ws` defaults to `None`)

**Step 7: Commit**

```bash
git add hooks/scripts/pre_compact.py hooks/scripts/test_hooks.py
git commit -m "include last 5 tasklog entries in RELOAD.md for post-compaction history"
```

---

### Task 3: PreCompact staleness flag

**Files:**
- Modify: `hooks/scripts/pre_compact.py:123-159` (main function)
- Modify: `hooks/scripts/reload.py:34-55` (main function)
- Test: `hooks/scripts/test_hooks.py`

**Step 1: Write the failing test**

Add to `hooks/scripts/test_hooks.py`:

```python
class TestPreCompactStalenessFlag:
    def test_stale_at_compaction_set_when_stale(self, workspace, state):
        state["turn_count"] = 10
        state["semantic_turn"] = 2
        # Simulate what pre_compact main() does
        from pre_compact import mark_staleness_at_compaction
        mark_staleness_at_compaction(state)
        assert state["stale_at_compaction"] is True

    def test_stale_at_compaction_not_set_when_fresh(self, workspace, state):
        state["turn_count"] = 5
        state["semantic_turn"] = 4
        from pre_compact import mark_staleness_at_compaction
        mark_staleness_at_compaction(state)
        assert state.get("stale_at_compaction") is False

    def test_reload_snippet_warns_when_stale_at_compaction(self, state):
        state["stale_at_compaction"] = True
        state["turn_count"] = 10
        state["semantic_turn"] = 2
        snippet = build_reload_snippet(state)
        assert "STATE WAS STALE" in snippet or "stale at compaction" in snippet.lower()
```

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest hooks/scripts/test_hooks.py::TestPreCompactStalenessFlag -v`
Expected: FAIL with "cannot import name 'mark_staleness_at_compaction'"

**Step 3: Write minimal implementation**

In `hooks/scripts/pre_compact.py`, add function:

```python
STALE_AT_COMPACTION_THRESHOLD = 3


def mark_staleness_at_compaction(state: dict):
    """Set stale_at_compaction flag based on current staleness."""
    current_turn = state.get("turn_count", 0)
    semantic_turn = state.get("semantic_turn", 0)
    turns_stale = max(0, current_turn - semantic_turn)
    state["stale_at_compaction"] = turns_stale > STALE_AT_COMPACTION_THRESHOLD
```

In `main()`, add before the `save_state` call:

```python
        mark_staleness_at_compaction(state)
```

In `build_reload_snippet`, update the staleness section. Replace the existing `if turns_stale > 5:` block with:

```python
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
```

**Step 4: Update reload.py for urgency**

In `hooks/scripts/reload.py`, after reading the reload file content, add a state check:

```python
        # Check if state was stale at compaction
        state_file = Path(cwd) / WORKSPACE_DIR / "STATE.json"
        stale_flag = False
        if state_file.exists():
            try:
                import json as _json
                st = _json.loads(state_file.read_text())
                stale_flag = st.get("stale_at_compaction", False)
            except Exception:
                pass

        urgency = ""
        if stale_flag:
            urgency = (
                "\nURGENT: State was stale when compaction happened. "
                "The reload context above may be inaccurate. "
                "Run /relay sync NOW before doing anything else.\n"
            )
```

Then include `urgency` in the output:

```python
            output = {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": (
                        "=== WORKSPACE RELOAD (post-compaction) ===\n"
                        f"{content}\n"
                        "=== END RELOAD ===\n"
                        f"{urgency}"
                        "Read .agent-workspace/STATE.json and .agent-workspace/EXEC_PACKET.md "
                        "for full context.\n"
                        "IMPORTANT: After resuming, verify that objective/next_actions/open_questions "
                        "still reflect reality. Update STATE.json if stale. Use /relay sync."
                    ),
                }
            }
```

**Step 5: Run tests**

Run: `python3 -m pytest hooks/scripts/test_hooks.py -v`
Expected: All tests pass

**Step 6: Commit**

```bash
git add hooks/scripts/pre_compact.py hooks/scripts/reload.py hooks/scripts/test_hooks.py
git commit -m "add stale_at_compaction flag and urgent reload warning"
```

---

### Task 4: Smarter nudge.py (staleness on session start)

**Files:**
- Modify: `hooks/scripts/nudge.py:18-68` (main function)
- Test: `hooks/scripts/test_hooks.py`

**Step 1: Write the failing tests**

Add to `hooks/scripts/test_hooks.py`:

```python
from nudge import build_nudge_message

class TestBuildNudgeMessage:
    def test_no_workspace(self):
        result = build_nudge_message(None)
        assert result is None

    def test_objective_set(self, state):
        state["workspace"]["objective"] = "do stuff"
        state["turn_count"] = 20
        state["semantic_turn"] = 1
        result = build_nudge_message(state)
        # Even if stale, nudge fires because state is stale
        assert result is not None
        assert "stale" in result

    def test_objective_set_and_fresh(self, state):
        state["workspace"]["objective"] = "do stuff"
        state["turn_count"] = 3
        state["semantic_turn"] = 2
        result = build_nudge_message(state)
        assert result is None

    def test_no_objective_with_artifacts(self, state):
        state["artifacts"] = {"a_1": {"path": "foo.py"}}
        state["turn_count"] = 3
        result = build_nudge_message(state)
        assert result is not None
        assert "no objective" in result.lower() or "objective" in result.lower()

    def test_no_objective_empty_workspace(self, state):
        result = build_nudge_message(state)
        assert result is not None
        assert "When you start working" in result

    def test_stale_with_objective(self, state):
        state["workspace"]["objective"] = "ship it"
        state["turn_count"] = 15
        state["semantic_turn"] = 2
        result = build_nudge_message(state)
        assert result is not None
        assert "13" in result  # 15 - 2 = 13 turns stale
        assert "/relay sync" in result
```

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest hooks/scripts/test_hooks.py::TestBuildNudgeMessage -v`
Expected: FAIL with "cannot import name 'build_nudge_message'"

**Step 3: Refactor nudge.py to extract testable function**

Replace `nudge.py` content with:

```python
#!/usr/bin/env python3
"""SessionStart hook: nudge agent on fresh/stale workspaces.

Fires on non-compact session starts. Checks for:
  - Missing objective (existing behavior)
  - Stale state from a previous session (new)
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from init_workspace import load_state, read_hook_stdin

WORKSPACE_DIR = ".agent-workspace"
STALE_SESSION_THRESHOLD = 5


def build_nudge_message(state: dict | None) -> str | None:
    """Build a nudge message based on workspace state. Returns None if no nudge needed."""
    if state is None:
        return None

    wk = state.get("workspace", {})
    has_objective = bool(wk.get("objective"))
    has_artifacts = len(state.get("artifacts", {})) > 0
    turn_count = state.get("turn_count", 0)
    semantic_turn = state.get("semantic_turn", 0)
    turns_stale = max(0, turn_count - semantic_turn)

    # Check staleness (even if objective is set)
    if has_objective and turns_stale > STALE_SESSION_THRESHOLD:
        return (
            f"Relay: workspace state is {turns_stale} turns stale from a previous session. "
            "Run /relay sync to update objective, next_actions, and open_questions."
        )

    # If objective is set and state is fresh, no nudge needed
    if has_objective:
        return None

    # No objective — nudge to set one
    if has_artifacts or turn_count > 0:
        return (
            f"Relay workspace active ({turn_count} turns, "
            f"{len(state.get('artifacts', {}))} artifacts) but no objective set. "
            "Run /relay objective <goal> or /relay sync to set one."
        )

    return (
        "Relay workspace exists but has no objective. "
        "When you start working, run /relay objective <goal> to set one."
    )


def main():
    hook_data = read_hook_stdin()
    if not hook_data:
        sys.exit(0)

    cwd = hook_data.get("cwd", "")
    if not cwd:
        sys.exit(0)

    # Don't fire on compact resumes — reload.py handles those
    source = hook_data.get("source", "")
    if source == "compact":
        sys.exit(0)

    ws = Path(cwd) / WORKSPACE_DIR
    if not ws.exists():
        sys.exit(0)

    try:
        state = load_state(ws)
        msg = build_nudge_message(state)
        if msg is None:
            sys.exit(0)

        output = {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": msg,
            }
        }
        print(json.dumps(output))
    except Exception:
        pass

    sys.exit(0)


if __name__ == "__main__":
    main()
```

**Step 4: Run tests**

Run: `python3 -m pytest hooks/scripts/test_hooks.py::TestBuildNudgeMessage -v`
Expected: PASS (6 tests)

**Step 5: Run full suite**

Run: `python3 -m pytest hooks/scripts/test_hooks.py -v`
Expected: All tests pass

**Step 6: Commit**

```bash
git add hooks/scripts/nudge.py hooks/scripts/test_hooks.py
git commit -m "expand nudge to detect stale state from previous sessions"
```

---

### Task 5: File content snapshots at PreCompact

**Files:**
- Modify: `hooks/scripts/pre_compact.py`
- Test: `hooks/scripts/test_hooks.py`

**Step 1: Write the failing test**

Add to `hooks/scripts/test_hooks.py`:

```python
from pre_compact import build_file_snapshots

class TestBuildFileSnapshots:
    def test_empty_working_set(self, tmp_path, state):
        result = build_file_snapshots(str(tmp_path), state)
        assert result == ""

    def test_captures_first_lines(self, tmp_path, state):
        (tmp_path / "main.py").write_text("line1\nline2\nline3\nline4\nline5\n")
        state["artifacts"] = {"a_1": {"path": "main.py", "kind": "code"}}
        state["working_set"] = ["a_1"]

        result = build_file_snapshots(str(tmp_path), state)
        assert "main.py" in result
        assert "line1" in result
        assert "line5" in result

    def test_skips_missing_files(self, tmp_path, state):
        state["artifacts"] = {"a_1": {"path": "gone.py", "kind": "code"}}
        state["working_set"] = ["a_1"]

        result = build_file_snapshots(str(tmp_path), state)
        assert "gone.py" in result
        assert "not found" in result.lower() or result.count("```") == 0

    def test_caps_total_size(self, tmp_path, state):
        big_content = "x" * 500 + "\n"
        for i in range(10):
            (tmp_path / f"file{i}.py").write_text(big_content * 20)
            state["artifacts"][f"a_{i}"] = {"path": f"file{i}.py", "kind": "code"}
            state["working_set"].append(f"a_{i}")

        result = build_file_snapshots(str(tmp_path), state, max_bytes=2048)
        assert len(result.encode()) <= 2048 + 200  # allow some header overhead

    def test_truncates_long_lines(self, tmp_path, state):
        long_line = "x" * 300 + "\n"
        (tmp_path / "wide.py").write_text(long_line * 5)
        state["artifacts"] = {"a_1": {"path": "wide.py", "kind": "code"}}
        state["working_set"] = ["a_1"]

        result = build_file_snapshots(str(tmp_path), state)
        # No single line should be longer than ~120 chars + truncation marker
        for line in result.split("\n"):
            assert len(line) < 200
```

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest hooks/scripts/test_hooks.py::TestBuildFileSnapshots -v`
Expected: FAIL with "cannot import name 'build_file_snapshots'"

**Step 3: Write minimal implementation**

In `hooks/scripts/pre_compact.py`, add:

```python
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
```

In `main()`, after writing RELOAD.md and before writing the summary, add:

```python
        # Write file snapshots
        snapshots = build_file_snapshots(cwd, state)
        if snapshots:
            (ws / "derived" / "file_snapshots.md").write_text(snapshots)
```

In `build_reload_snippet`, before `## Instructions`, add a reference:

```python
    # Reference file snapshots if workspace is available
    if ws is not None and (ws / "derived" / "file_snapshots.md").exists():
        lines += [
            "",
            "## File Snapshots",
            "",
            "See `.agent-workspace/derived/file_snapshots.md` for first lines of working set files.",
        ]
```

**Step 4: Run tests**

Run: `python3 -m pytest hooks/scripts/test_hooks.py::TestBuildFileSnapshots -v`
Expected: PASS (5 tests)

**Step 5: Run full suite**

Run: `python3 -m pytest hooks/scripts/test_hooks.py -v`
Expected: All tests pass

**Step 6: Commit**

```bash
git add hooks/scripts/pre_compact.py hooks/scripts/test_hooks.py
git commit -m "snapshot first lines of working set files at pre-compact"
```

---

### Task 6: Directive post-compaction instructions

**Files:**
- Modify: `hooks/scripts/reload.py:34-55`
- Modify: `hooks/scripts/pre_compact.py` (build_reload_snippet Instructions section)
- Test: `hooks/scripts/test_hooks.py`

**Step 1: Write the failing test**

Add to `hooks/scripts/test_hooks.py`:

```python
class TestReloadInstructions:
    def test_instructions_are_numbered(self, state):
        snippet = build_reload_snippet(state)
        assert "1." in snippet
        assert "2." in snippet

    def test_instructions_reference_tasklog(self, state):
        snippet = build_reload_snippet(state)
        assert "TASKLOG.md" in snippet

    def test_instructions_reference_relay_sync(self, state):
        snippet = build_reload_snippet(state)
        assert "/relay sync" in snippet
```

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest hooks/scripts/test_hooks.py::TestReloadInstructions -v`
Expected: FAIL (instructions currently aren't numbered)

**Step 3: Update build_reload_snippet instructions section**

In `hooks/scripts/pre_compact.py`, replace the `## Instructions` section in `build_reload_snippet`:

```python
    lines += [
        "",
        "## After Resuming",
        "",
        "1. Read `.agent-workspace/TASKLOG.md` for what happened recently",
        "2. Read `.agent-workspace/derived/file_snapshots.md` for code context (if it exists)",
        "3. Run `/relay sync` to verify and update objective, next_actions, and open_questions",
        "4. Read `.agent-workspace/STATE.json` only if you need full artifact details",
    ]
```

**Step 4: Update reload.py injection text**

In `hooks/scripts/reload.py`, replace the trailing text in additionalContext:

```python
                    "additionalContext": (
                        "=== WORKSPACE RELOAD (post-compaction) ===\n"
                        f"{content}\n"
                        "=== END RELOAD ===\n"
                        f"{urgency}"
                        "Follow the 'After Resuming' checklist above. "
                        "Do NOT skip step 3 (/relay sync)."
                    ),
```

**Step 5: Run tests and fix any broken assertions**

Run: `python3 -m pytest hooks/scripts/test_hooks.py -v`

Check existing tests — `TestBuildReloadSnippet` tests may need updating since the Instructions section text changed. The key assertions to check:
- `test_default_state`: checks `"_Not set._"` and `"Compaction #1"` — should still pass
- No existing test checks for the exact "Read `.agent-workspace/STATE.json`" text

Expected: All tests pass (or fix assertion text if needed)

**Step 6: Commit**

```bash
git add hooks/scripts/pre_compact.py hooks/scripts/reload.py hooks/scripts/test_hooks.py
git commit -m "replace suggestive reload instructions with numbered checklist"
```

---

### Task 7: Error logging

**Files:**
- Modify: `hooks/scripts/init_workspace.py`
- Modify: `hooks/scripts/pack.py`
- Modify: `hooks/scripts/pre_compact.py`
- Modify: `hooks/scripts/post_tool_use.py`
- Modify: `hooks/scripts/nudge.py`
- Modify: `hooks/scripts/reload.py`
- Test: `hooks/scripts/test_hooks.py`

**Step 1: Write the failing test**

Add to `hooks/scripts/test_hooks.py`:

```python
from init_workspace import log_error

class TestLogError:
    def test_creates_log_file(self, workspace):
        log_error(workspace, "test_hook", ValueError("boom"))
        log_file = workspace / "errors.log"
        assert log_file.exists()
        content = log_file.read_text()
        assert "test_hook" in content
        assert "boom" in content

    def test_appends_entries(self, workspace):
        log_error(workspace, "hook_a", ValueError("err1"))
        log_error(workspace, "hook_b", RuntimeError("err2"))
        content = (workspace / "errors.log").read_text()
        assert "hook_a" in content
        assert "hook_b" in content
        assert "err1" in content
        assert "err2" in content

    def test_caps_at_50_entries(self, workspace):
        for i in range(60):
            log_error(workspace, f"hook_{i}", ValueError(f"err_{i}"))
        content = (workspace / "errors.log").read_text()
        assert "hook_59" in content
        assert "hook_10" in content
        assert "hook_9" not in content

    def test_never_raises(self, tmp_path):
        # Even with a non-existent workspace, log_error should not raise
        bad_ws = tmp_path / "nonexistent"
        log_error(bad_ws, "test", ValueError("x"))  # should not raise
```

**Step 2: Run test to verify it fails**

Run: `python3 -m pytest hooks/scripts/test_hooks.py::TestLogError -v`
Expected: FAIL with "cannot import name 'log_error'"

**Step 3: Write minimal implementation**

In `hooks/scripts/init_workspace.py`, add:

```python
import traceback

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
```

**Step 4: Run tests**

Run: `python3 -m pytest hooks/scripts/test_hooks.py::TestLogError -v`
Expected: PASS (4 tests)

**Step 5: Update all hook scripts to use log_error**

In each hook script, replace `except Exception: pass` with:

**pack.py:**
```python
    except Exception as exc:
        try:
            from init_workspace import log_error
            log_error(ws, "pack", exc)
        except Exception:
            pass
```

Note: `ws` may not be defined if ensure_workspace failed. Guard for that:
```python
    except Exception as exc:
        try:
            from init_workspace import log_error
            log_error(Path(cwd) / ".agent-workspace", "pack", exc)
        except Exception:
            pass
```

**pre_compact.py**, **post_tool_use.py**, **nudge.py**, **reload.py**: same pattern, with appropriate hook names (`"pre_compact"`, `"post_tool_use"`, `"nudge"`, `"reload"`).

For scripts where `cwd` might not be set yet, use a safe fallback:
```python
    except Exception as exc:
        try:
            if cwd:
                from init_workspace import log_error
                log_error(Path(cwd) / ".agent-workspace", "hook_name", exc)
        except Exception:
            pass
```

**Step 6: Run full suite**

Run: `python3 -m pytest hooks/scripts/test_hooks.py -v`
Expected: All tests pass

**Step 7: Commit**

```bash
git add hooks/scripts/init_workspace.py hooks/scripts/pack.py hooks/scripts/pre_compact.py hooks/scripts/post_tool_use.py hooks/scripts/nudge.py hooks/scripts/reload.py hooks/scripts/test_hooks.py
git commit -m "add error logging to all hooks, replacing silent except:pass blocks"
```

---

### Task 8: Tests for nudge.py

> **Note:** If Task 4 was completed, `TestBuildNudgeMessage` already covers the core logic. This task adds integration-style tests for the `main()` flow and edge cases.

**Files:**
- Test: `hooks/scripts/test_hooks.py`

**Step 1: Write the tests**

These test `build_nudge_message` edge cases not covered by Task 4:

```python
class TestNudgeEdgeCases:
    def test_none_state(self):
        assert build_nudge_message(None) is None

    def test_zero_staleness_with_objective(self, state):
        state["workspace"]["objective"] = "goal"
        state["turn_count"] = 0
        state["semantic_turn"] = 0
        assert build_nudge_message(state) is None

    def test_exactly_at_threshold(self, state):
        state["workspace"]["objective"] = "goal"
        state["turn_count"] = 5
        state["semantic_turn"] = 0
        # 5 == STALE_SESSION_THRESHOLD, needs to be > threshold
        assert build_nudge_message(state) is None

    def test_one_above_threshold(self, state):
        state["workspace"]["objective"] = "goal"
        state["turn_count"] = 6
        state["semantic_turn"] = 0
        result = build_nudge_message(state)
        assert result is not None
        assert "6 turns stale" in result

    def test_negative_staleness_clamped(self, state):
        state["workspace"]["objective"] = "goal"
        state["turn_count"] = 2
        state["semantic_turn"] = 10
        assert build_nudge_message(state) is None
```

**Step 2: Run tests**

Run: `python3 -m pytest hooks/scripts/test_hooks.py::TestNudgeEdgeCases -v`
Expected: PASS (5 tests)

**Step 3: Commit**

```bash
git add hooks/scripts/test_hooks.py
git commit -m "add edge case tests for nudge message builder"
```

---

### Task 9: Tests for entire_bridge.py

**Files:**
- Test: `hooks/scripts/test_hooks.py`

**Step 1: Write the tests**

```python
from unittest.mock import patch
from entire_bridge import detect_entire, write_relay_context

class TestDetectEntire:
    def test_no_entire_dir(self, tmp_path):
        assert detect_entire(str(tmp_path)) is False

    def test_entire_dir_without_settings(self, tmp_path):
        (tmp_path / ".entire").mkdir()
        assert detect_entire(str(tmp_path)) is False

    def test_entire_dir_with_settings_no_binary(self, tmp_path):
        (tmp_path / ".entire").mkdir()
        (tmp_path / ".entire" / "settings.json").write_text("{}")
        with patch("shutil.which", return_value=None):
            assert detect_entire(str(tmp_path)) is False

    def test_entire_dir_with_settings_and_binary(self, tmp_path):
        (tmp_path / ".entire").mkdir()
        (tmp_path / ".entire" / "settings.json").write_text("{}")
        with patch("shutil.which", return_value="/usr/local/bin/entire"):
            assert detect_entire(str(tmp_path)) is True


class TestWriteRelayContext:
    def test_writes_markdown(self, tmp_path, state):
        (tmp_path / ".entire" / "metadata" / "sess123").mkdir(parents=True)
        state["workspace"]["objective"] = "test goal"
        state["turn_count"] = 5
        write_relay_context(str(tmp_path), "sess123", state)
        out = tmp_path / ".entire" / "metadata" / "sess123" / "relay-context.md"
        assert out.exists()
        content = out.read_text()
        assert "test goal" in content
        assert "Relay Context" in content

    def test_creates_metadata_dir(self, tmp_path, state):
        (tmp_path / ".entire").mkdir()
        write_relay_context(str(tmp_path), "new_sess", state)
        out = tmp_path / ".entire" / "metadata" / "new_sess" / "relay-context.md"
        assert out.exists()

    def test_skips_empty_session_id(self, tmp_path, state):
        write_relay_context(str(tmp_path), "", state)
        # Should not create any files
        assert not (tmp_path / ".entire" / "metadata").exists()

    def test_empty_state(self, tmp_path, state):
        (tmp_path / ".entire").mkdir()
        write_relay_context(str(tmp_path), "sess", state)
        content = (tmp_path / ".entire" / "metadata" / "sess" / "relay-context.md").read_text()
        assert "_Not set._" in content
        assert "_None._" in content
        assert "_Empty._" in content
```

**Step 2: Run tests**

Run: `python3 -m pytest hooks/scripts/test_hooks.py::TestDetectEntire hooks/scripts/test_hooks.py::TestWriteRelayContext -v`
Expected: PASS (8 tests)

**Step 3: Commit**

```bash
git add hooks/scripts/test_hooks.py
git commit -m "add test coverage for entire_bridge.py"
```

---

### Task 10: Migrate.sh improvements

**Files:**
- Modify: `scripts/migrate.sh`

**Step 1: Add --dry-run flag**

At the top of `migrate.sh`, after `set -euo pipefail`:

```bash
DRY_RUN=false
if [[ "${1:-}" == "--dry-run" ]]; then
    DRY_RUN=true
    echo "(dry-run mode — no changes will be made)"
    echo ""
fi
```

**Step 2: Add idempotency and dry-run guards**

Wrap each destructive operation. For the settings.json section, add at the top:

```bash
if [ -f "$SETTINGS" ]; then
    if $DRY_RUN; then
        echo "  [dry-run] would process settings.json for workspace hook removal"
    else
        # existing python3 block...
    fi
```

For the CLAUDE.md section:

```bash
if [ -f "$CLAUDE_MD" ]; then
    if $DRY_RUN; then
        echo "  [dry-run] would process CLAUDE.md for workspace recovery section removal"
    else
        # existing python3 block...
    fi
```

For the hooks directory removal:

```bash
if [ -d "$HOOKS_DIR" ]; then
    if $DRY_RUN; then
        echo "  [dry-run] would remove $HOOKS_DIR"
    else
        rm -r "$HOOKS_DIR"
        echo "  hooks/workspace/: removed directory"
    fi
```

**Step 3: Add backup before removal**

Before `rm -r "$HOOKS_DIR"`, add:

```bash
        BACKUP_DIR="/tmp/relay-migrate-backup/$(date +%Y%m%d_%H%M%S)"
        mkdir -p "$BACKUP_DIR"
        cp -r "$HOOKS_DIR" "$BACKUP_DIR/"
        echo "  hooks/workspace/: backed up to $BACKUP_DIR"
```

**Step 4: Test manually**

Run: `bash scripts/migrate.sh --dry-run`
Expected: Prints what it would do without making changes.

Run: `bash scripts/migrate.sh`
Expected: Prints "already clean" messages (already migrated).

**Step 5: Commit**

```bash
git add scripts/migrate.sh
git commit -m "add --dry-run flag and backup to migrate.sh"
```

---

### Task 11: Deploy and verify

**Step 1: Run full test suite**

Run: `python3 -m pytest hooks/scripts/test_hooks.py -v`
Expected: All tests pass

**Step 2: Deploy**

Run: `bash scripts/deploy.sh`
Expected: "deployed relay to ..."

**Step 3: Update BACKLOG.md**

Mark all 10 items as done:

```bash
git add BACKLOG.md
git commit -m "mark guardrails backlog items as complete"
```
