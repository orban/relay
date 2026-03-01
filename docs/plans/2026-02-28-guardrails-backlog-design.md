---
title: "Guardrails backlog: sync friction + richer reload"
type: backlog
date: 2026-02-28
theme: guardrails
---

# Guardrails backlog

## Problem

Two recurring pain points with Relay:

1. **Manual state hygiene** — Agents forget to run `/relay sync`, so semantic state (objective, next_actions, open_questions, hypothesis) goes stale. The staleness nudges in EXEC_PACKET.md are easy to ignore because agents don't re-read that file mid-session.

2. **Context loss across compaction** — RELOAD.md carries objective, hypothesis, open questions, next actions, and working set paths. That's skeletal. After compaction, the agent knows *what* it was working on but lacks *recent history* and *concrete code context* to resume effectively.

## Theme

**Guardrails** — make syncing so low-friction it happens naturally, add harder-to-ignore reminders, and pack more useful context into what survives compaction. No LLM-in-the-loop, no external dependencies.

## Backlog

### P1: Stop hook periodic sync reminder via hookSpecificOutput

**Problem:** Staleness warnings in EXEC_PACKET.md are invisible unless the agent re-reads the file.

**Solution:** Every N turns (default 8), the Stop hook emits `hookSpecificOutput` with `additionalContext` — a short message injected directly into the agent's context: "Relay: workspace state is N turns stale. Run /relay sync."

**Files:** `hooks/scripts/pack.py`

**Acceptance:** Agent sees sync reminder in conversation context at configurable intervals.

### P2: Tasklog excerpt in RELOAD.md

**Problem:** RELOAD.md has objective/hypothesis/questions/actions/working-set but no recent history. The agent doesn't know what happened in the last few turns.

**Solution:** `pre_compact.py` includes the last 5 tasklog entries in RELOAD.md under a "## Recent History" section. Each entry already has turn number, status, artifact counts, staleness, and a context line.

**Files:** `hooks/scripts/pre_compact.py`

**Acceptance:** RELOAD.md contains recent tasklog entries. Agent can reconstruct recent flow after compaction.

### P3: PreCompact staleness flag

**Problem:** If state is stale when compaction hits, RELOAD.md inherits that staleness and the agent starts from a bad foundation.

**Solution:** At PreCompact, check staleness. If >3 turns stale, set `stale_at_compaction: true` in STATE.json and write a prominent warning into RELOAD.md: "STATE WAS STALE AT COMPACTION. The fields above may not reflect reality. Run /relay sync immediately." The reload.py hook can key off this flag to make the post-compaction injection more urgent.

**Files:** `hooks/scripts/pre_compact.py`, `hooks/scripts/reload.py`

**Acceptance:** Post-compaction reload makes it unambiguous when state was stale.

### P4: Smarter nudge.py (staleness on session start)

**Problem:** `nudge.py` only fires when objective is null. Stale state from a previous session isn't flagged on new session start.

**Solution:** Expand nudge to also fire when `turn_count - semantic_turn > 5` on any non-compact session start. Message: "Relay: workspace state is N turns stale from a previous session. Run /relay sync to update."

**Files:** `hooks/scripts/nudge.py`

**Acceptance:** Starting a new conversation on a workspace with stale leftover state triggers a visible warning.

### P5: File content snapshots at PreCompact

**Problem:** Working set in RELOAD.md shows file paths but not content. The agent has to re-read files after compaction to remember what they contain.

**Solution:** At PreCompact, for each working set file, read the first 10 lines and write them to `derived/file_snapshots.md`. Reference this file from RELOAD.md. Cap total snapshot size at 2KB to avoid bloating reload context.

**Files:** `hooks/scripts/pre_compact.py`

**Acceptance:** `derived/file_snapshots.md` exists after compaction. RELOAD.md references it.

### P6: Post-compaction auto-read instructions

**Problem:** RELOAD.md says "Read STATE.json for full state" as a suggestion. Agents treat suggestions as optional.

**Solution:** Restructure reload.py's injected context to include a concrete checklist:
- "1. Read .agent-workspace/TASKLOG.md for recent history"
- "2. Read .agent-workspace/derived/file_snapshots.md for code context"
- "3. Run /relay sync to update stale fields"

**Files:** `hooks/scripts/reload.py`

**Acceptance:** Post-compaction injection includes numbered action items, not just suggestions.

### P7: Error logging

**Problem:** Every hook has `except Exception: pass`. Failures are completely silent.

**Solution:** Add `log_error(ws, hook_name, exception)` to `init_workspace.py`. Appends timestamp, hook name, and traceback to `.agent-workspace/errors.log`. Cap at 50 entries (oldest trimmed). All hooks call this instead of bare `pass`.

**Files:** `hooks/scripts/init_workspace.py`, all hook scripts

**Acceptance:** Hook failures appear in `errors.log`. Log doesn't grow unbounded.

### P8: Tests for nudge.py

**Problem:** Deployed hook with no test coverage.

**Cases:**
- No workspace dir → exits cleanly
- Compact source → exits cleanly (reload.py handles those)
- Objective already set → exits cleanly
- No objective, has artifacts → nudges with artifact count
- No objective, no artifacts, turn_count > 0 → nudges
- Fresh empty workspace → nudges with "when you start working" message

**Files:** `hooks/scripts/test_hooks.py`

**Acceptance:** All nudge cases covered. Tests pass.

### P9: Tests for entire_bridge.py

**Problem:** Optional integration with zero test coverage.

**Cases:**
- `detect_entire`: no .entire dir, .entire without settings.json, .entire with settings.json
- `write_relay_context`: correct markdown output, handles empty state, handles missing session_id
- `create_checkpoint`: mocked subprocess calls, stages files, skips commit when no diff

**Files:** `hooks/scripts/test_hooks.py`

**Acceptance:** entire_bridge functions covered. Tests pass without requiring entire to be installed.

### P10: Migrate.sh improvements

**Problem:** Migration script is basic — fails on re-run, no dry-run, no backup.

**Solution:** Add `--dry-run` flag (print what would happen), idempotency checks (skip if already migrated), and backup removed files to `/tmp/relay-migrate-backup/`.

**Files:** `scripts/migrate.sh`

**Acceptance:** Running migrate twice doesn't error. `--dry-run` shows changes without making them.
