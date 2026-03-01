# Relay v2: Read Tracking, Git Awareness, Auto Objective, Compaction Prediction

> Four features that reduce sync friction and make reload context richer.

## Context

Relay currently tracks Write/Edit artifacts, detects staleness, and survives compaction. But it's blind to reads, has no git context, requires manual objective setting, and treats compaction as a surprise. These four features address those gaps.

## Feature 1: Read Tracking

**Problem:** The agent reads 50-100 files per session. When compaction hits, that context vanishes. RELOAD.md only knows about files that were *written*.

**Design:** Track the last 20 unique file paths read by the agent. Re-reading a file updates its timestamp and moves it to the end of the list. No artifact IDs, no provenance — just breadcrumbs.

### Data model

New field in STATE.json:

```json
"recently_read": [
  {"path": "src/auth.py", "last_read": "2026-03-01T12:00:00"},
  {"path": "tests/test_auth.py", "last_read": "2026-03-01T12:01:00"}
]
```

Capped at 20 unique paths.

### Hook changes

**hooks.json:** Add a second PostToolUse entry:

```json
{
  "matcher": "Read",
  "hooks": [
    {
      "type": "command",
      "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/post_tool_use.py",
      "timeout": 10
    }
  ]
}
```

**post_tool_use.py:** When `tool_name == "Read"`:

1. Extract `file_path` from `tool_input`
2. Skip if path contains `.agent-workspace`
3. Make path relative to cwd
4. Search `recently_read` for existing entry with same path
5. If found, update `last_read` and move to end
6. If not found, append new entry
7. If len > 20, trim from front
8. Save state

No artifact creation, no working set manipulation.

### Output changes

- `build_reload_snippet()` in pre_compact.py: Add "## Recently Consulted Files" section listing paths from `recently_read` (just paths, no timestamps — keep it scannable)
- `rebuild_exec_packet()` in pack.py: Add compact "Recently Read" list after Working Set table

### What it doesn't do

- No dependency inference from reads
- No "read count" or frequency weighting
- No full artifact tracking for reads

---

## Feature 6: Git Awareness

**Problem:** Relay has zero git context. After compaction the agent doesn't know what branch it's on or which files have uncommitted changes.

**Design:** Capture branch name and which working-set artifact paths are dirty (uncommitted). Store in state, include in RELOAD.md.

### Data model

New field in STATE.json:

```json
"git": {
  "branch": "feature/oauth",
  "dirty_artifacts": ["src/auth.py", "src/login.py"],
  "captured_at": "2026-03-01T12:05:00"
}
```

### Implementation

New function in pack.py:

```python
def capture_git_context(cwd: str, state: dict) -> dict | None:
```

1. Run `git branch --show-current` with 3s timeout → branch name
2. Collect all working-set artifact paths
3. Run `git diff --quiet -- <path1> <path2> ...` with 3s timeout
4. If exit code != 0, run `git diff --name-only -- <paths>` to get the dirty subset
5. Return `{"branch": ..., "dirty_artifacts": [...], "captured_at": ...}` or None on failure

Called in `pack.py` `main()` after `rebuild_exec_packet`, before save. Uses same skip-guard as existing pack logic (doesn't run when nothing changed). All git calls wrapped in try/except — if git isn't available, `state["git"]` stays None.

### Output changes

- `build_reload_snippet()`: Add "## Git Context" section with branch name and dirty file list. Only appears when `state["git"]` is not None.
- `rebuild_exec_packet()`: Add one-line "Branch: X" and list of uncommitted working-set files.

### What it doesn't do

- No remote tracking (ahead/behind)
- No commit history
- No merge conflict detection
- No tracking of files outside the working set

---

## Feature 2: Automatic Objective Inference

**Problem:** The objective is null until the agent runs `/relay sync` or `/relay objective`. Most sessions, it doesn't until nagged at turn 8. The first few turns of context (which often contain the clearest statement of intent) are wasted.

**Design:** During the first 3 turns, if objective is null, extract a draft from the agent's own output. Tag it `[auto]` so it's clearly machine-generated.

### Implementation

New function in pack.py:

```python
def infer_objective(state: dict, hook_data: dict) -> bool:
```

1. Guard: `state["workspace"]["objective"]` is not None → return False
2. Guard: `state["turn_count"] > 3` → return False
3. Extract `last_assistant_message` from hook_data
4. Find first substantive line:
   - Skip empty lines
   - Skip lines starting with `#` or `|` (markdown headers/tables)
   - Skip lines under 10 characters
5. Truncate to 120 chars
6. Set `state["workspace"]["objective"] = "[auto] " + line`
7. Update `workspace_hash` and `semantic_turn` (resets staleness)
8. Return True

Called in `pack.py` `main()` before `rebuild_exec_packet` so the exec packet reflects the new objective.

### Behavior with other features

- `/relay sync` and `/relay objective` always overwrite, regardless of `[auto]` prefix
- `build_nudge_message()` in nudge.py: treat `[auto]` objectives the same as human-set ones (no special casing needed — if the auto objective is wrong, staleness will eventually trigger a sync nudge)
- If `last_assistant_message` is empty or has no substantive lines, nothing happens — the "no objective" nudge continues firing

### Edge cases

- Agent sets objective manually on turn 1 → guard catches on turn 2, no overwrite
- Agent's first message is just "Hello!" → no line passes the 10-char filter → no auto-objective
- Auto objective is wrong → agent can fix with `/relay sync` at any time

---

## Feature 4: Compaction Prediction

**Problem:** Compaction is always a surprise. The agent gets interrupted mid-thought with no warning. By the time PreCompact fires, it's too late to sync.

**Design:** Track when compactions happen (turn count at each compaction). Use the average to predict the next one. Warn the agent to sync before it hits.

### Data model

New field in STATE.json:

```json
"compaction_history": [82, 95, 78]
```

Array of turn counts at which past compactions occurred. Capped at 10 entries (last 10 compactions).

### Prediction logic

```python
def predict_next_compaction(history: list[int]) -> int:
    if not history:
        return 80  # default assumption
    return int(sum(history) / len(history))
```

### Warning tiers

- `turn_count >= predicted - 15`: "Compaction approaching (~N turns). Consider running /relay sync."
- `turn_count >= predicted - 5`: "Compaction imminent (~N turns). Run /relay sync NOW."

### Implementation

**pre_compact.py** `main()`: Before the existing `compaction_count` bump:

```python
history = state.setdefault("compaction_history", [])
history.append(state.get("turn_count", 0))
if len(history) > 10:
    state["compaction_history"] = history[-10:]
```

**pack.py:** New function:

```python
def compaction_warning(state: dict) -> str | None:
```

1. Get `compaction_history` (default empty)
2. Predict next compaction turn
3. Calculate `remaining = predicted - turn_count`
4. If remaining <= 5: return urgent warning
5. If remaining <= 15: return approaching warning
6. Else: return None

Called in `pack.py` `main()` alongside `build_sync_reminder()`. Both can fire in the same turn — they're independent. Critical compaction warnings use `decision: "block"` with `reason`; informational notifications written to `derived/notifications.txt` for SessionStart pickup.

### Edge cases

- First session (no history): default to 80 turns → first warning at turn 65
- Very short sessions (heavy artifacts, compact at turn 20): history adapts, next prediction drops
- Session that goes 200 turns without compacting: warnings fire but no harm done — syncing is always good
- History capped at 10 entries to prevent drift from ancient sessions

---

## Cross-cutting concerns

### STATE.json additions

Three new fields added to `INITIAL_STATE` in init_workspace.py:

```json
{
  "recently_read": [],
  "git": null,
  "compaction_history": []
}
```

Existing workspaces get these via `.get()` with defaults. No migration script needed.

### hooks.json change

One new entry: PostToolUse matcher for `Read` (same script, different matcher).

### Files modified

| File | Changes |
|------|---------|
| `init_workspace.py` | Add 3 fields to INITIAL_STATE |
| `post_tool_use.py` | Add Read handling code path |
| `pack.py` | Add `capture_git_context`, `infer_objective`, `compaction_warning` |
| `pre_compact.py` | Record compaction in history, add read/git sections to reload snippet |
| `hooks.json` | Add Read matcher for PostToolUse |
| `test_hooks.py` | Tests for all new functions |

No new scripts. No new hook types.

### Performance

- Git calls: ~50ms per pack (2 subprocess calls with 3s timeouts)
- Read tracking: negligible (list append/dedup)
- Compaction prediction: negligible (arithmetic on small list)
- Total added overhead per pack cycle: ~50ms in the common case

### Testing strategy

Each feature's logic lives in a pure or near-pure function that can be unit tested without hooks:

- `recently_read` list manipulation (add, dedup, cap)
- `capture_git_context` with mocked subprocess
- `infer_objective` with various message shapes
- `compaction_warning` with various history arrays
- `predict_next_compaction` with edge cases (empty, single, many)
- Integration: `build_reload_snippet` includes new sections when data is present, omits when absent
