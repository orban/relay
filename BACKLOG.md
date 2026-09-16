# Backlog

## Deploy workflow

- [x] `scripts/deploy.sh` — rsync source to `~/.claude/plugins/cache/ryo-marketplace/relay/1.0.0/`, excluding `.git`, `.agent-workspace`, `__pycache__`, `docs`. One command to update the installed plugin after editing source.

## Working set eviction

- [x] Cap working set size (e.g. 10 most recent artifacts). When a new artifact is added and the set is full, evict the oldest entry. Keeps RELOAD.md and EXEC_PACKET.md from growing unbounded after long sessions.

## TASKLOG pruning

- [x] Cap TASKLOG.md to last N turns (e.g. 50). On each pack, trim entries older than the cap. Or keep a rolling window: full detail for last 10 turns, one-line summaries for the rest.

## Stale artifact cleanup

- [x] On pack, check if artifact paths still exist on disk. If a file was deleted, mark the artifact as stale or remove it. Currently artifacts accumulate even for files that no longer exist.

## `/relay forget` command

- [x] Remove a specific artifact from the working set and optionally from the artifact registry. Useful when you're done with a file and don't want it polluting reload context.

## `/relay objective` command

- [x] Set or update `workspace.objective` directly: `/relay objective "fix the auth bug"`. Currently there's no way to set it without editing STATE.json by hand.

## Reduce stop hook overhead

- [x] Pack is running on every Stop and SubagentStop. For short turns that didn't produce any artifacts, skip the full rebuild. Check if any artifacts were modified since `last_pack_turn` before doing work.

## Staleness detection

- [x] Track workspace hash and semantic_turn to detect when semantic state goes stale. Three-tier warnings (fresh, mild at 6 turns, loud at 16 turns). Negative staleness clamped.

## SessionStart nudge

- [x] Fire on non-compact session starts when workspace exists but objective is null. Injects a reminder to set one.

## Test suite

- [x] 77 pytest tests covering all hook scripts, utility functions, nudge edge cases, entire_bridge, and error logging.

---

## Guardrails backlog (2026-02-28)

> Theme: reduce sync friction + enrich reload context.
> Full design: `docs/plans/2026-02-28-guardrails-backlog-design.md`

### Sync guardrails

- [x] **P1: Stop hook periodic sync reminder** — Every 8 turns, emit `hookSpecificOutput` with a sync nudge directly into agent context.
- [x] **P3: PreCompact staleness flag** — Set `stale_at_compaction: true` and write prominent warning in RELOAD.md when state is >3 turns stale at compaction time.
- [x] **P4: Smarter nudge.py** — Also fire when staleness > 5 on non-compact session start, not just when objective is null.

### Richer reload

- [x] **P2: Tasklog excerpt in RELOAD.md** — Include last 5 tasklog entries in RELOAD.md for recent history context.
- [x] **P5: File content snapshots** — At PreCompact, snapshot first 10 lines of working set files to `derived/file_snapshots.md`.
- [x] **P6: Directive post-compaction instructions** — Replace "Read STATE.json" suggestion with numbered action checklist in reload.py injection.

### Infrastructure

- [x] **P7: Error logging** — Replace bare `except: pass` with `log_error()` helper that writes to `.agent-workspace/errors.log`.
- [x] **P8: Tests for nudge.py** — Cover all branches: no workspace, compact source, objective set, no objective with/without artifacts.
- [x] **P9: Tests for entire_bridge.py** — Cover detect_entire, write_relay_context, create_checkpoint with mocked subprocess.
- [x] **P10: Migrate.sh improvements** — Add `--dry-run`, idempotency checks, backup of removed files.

---

## Relay v2 features (2026-03-01)

> Theme: richer context capture with zero agent effort.
> Full design: `docs/plans/2026-03-01-relay-v2-design.md`

- [x] **Read tracking** — PostToolUse hook now fires on `Read` (not just Write/Edit). Tracks `recently_read` list (last 5 unique paths), surfaced in EXEC_PACKET.md and RELOAD.md.
- [x] **Git awareness** — `capture_git_context()` in pack.py reads branch, status, and recent commits. Stored in `state["git"]`, rendered in EXEC_PACKET.md and RELOAD.md.
- [x] **Automatic objective inference** — `infer_objective()` extracts objective from first assistant message when `workspace.objective` is null. Tagged `[auto]`.
- [x] **Compaction prediction** — `predict_next_compaction()` uses interval-based math from compaction history. Critical warnings emitted via `decision: "block"` on Stop; informational via `derived/notifications.txt` for SessionStart pickup.
- [x] **Test suite expansion** — 116 tests (up from 77).

---

## Seamless state tracking (2026-03-01)

> Theme: keep workspace state fresh without blocking the agent.
> Full design: `docs/plans/2026-03-01-seamless-state-tracking.md`

### Layer 1: Structured markers (synchronous)

- [x] **Marker parsing** — `parse_markers()` extracts `<!-- relay:field value -->` HTML comments from assistant messages. Supports: `objective`, `next`, `question`, `hypothesis`, `done`.
- [x] **Marker application** — `apply_markers()` writes parsed values to workspace state. Lists replace per-turn (not append). Values tagged `[auto]`.
- [x] **Staleness reset** — Applying markers resets `semantic_turn` and `workspace_hash`, clearing staleness warnings.

### Layer 2: Async LLM extraction (background)

- [x] **extract_state.py** — Background script that calls `claude --print --model haiku` with eval-harness isolation flags (`--setting-sources local`, `--strict-mcp-config`, `--dangerously-skip-permissions`) to infer state changes. Writes `derived/pending_suggestions.json`. 30s timeout, prompt via stdin, fails silently.
- [x] **Suggestion lifecycle** — `check_pending_suggestions()` reads pending file, checks 3-turn TTL, writes notification to `derived/notifications.txt` (surfaced by nudge.py on next SessionStart). Stale suggestions auto-deleted.
- [x] **Extraction interval** — Only spawns every 5 turns when no markers were found that turn. Explicit markers always take priority.

### Agent training

- [x] **Nudge marker tip** — SessionStart hook always injects marker syntax reference (~50 tokens) so the agent knows the `<!-- relay:* -->` syntax.
- [x] **`/relay accept` command** — Applies pending suggestions from async extraction with `[auto]` prefix. Checks TTL, updates staleness.

### Auto-apply

- [x] **Auto-apply suggestions** — `check_pending_suggestions()` now applies suggestions directly instead of gating on `/relay accept`. Type guards for malformed LLM output. Markers take priority over suggestions on the same turn. `/relay accept` deprecated. 151 tests.

### Tests

- [x] **Test suite expansion** — 146 tests (up from 116). 30 new tests covering marker parsing, application, suggestion TTL, extraction spawning, and nudge tip injection.

---

## Ideas from Cortex TMS (2026-03-01)

> Inspired by https://github.com/cortex-tms/cortex-tms. Different tool (doc governance CLI), but a few patterns worth adapting.

- [ ] **Configurable thresholds** — Move `SUGGESTION_TTL_TURNS`, `EXTRACTION_INTERVAL`, `STALE_SESSION_THRESHOLD`, working set cap, etc. into a `config` key in STATE.json or a `.relayrc` file. Let users tune without editing plugin source.
- [ ] **HOT/WARM/COLD artifact tiering** — Auto-tier artifacts by recency/access frequency instead of a flat capped list. HOT = always in EXEC_PACKET, WARM = in INDEX but loaded on demand, COLD = tracked but not surfaced. Smarter working set without raising the cap.
- [ ] **Pre-commit staleness check** — Install an optional git pre-commit hook that warns when `semantic_turn` is far behind `turn_count`. "Relay state is 15 turns stale — run /relay sync before committing?"
- [ ] **Strict staleness blocking** — Extend the Stop hook's `decision: "block"` pattern (currently compaction-only) to trigger on extreme staleness. Force a sync when the agent has drifted too far.
- [ ] **Dry-run for /relay sync** — Show what *would* change without writing STATE.json. Useful when the user wants to preview the diff before committing to new semantic state.
