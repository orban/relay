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

- [x] 34 pytest tests covering hash_workspace, staleness_warning, cleanup_stale_artifacts, rebuild_index, rebuild_exec_packet, tasklog, build_reload_snippet, build_summary, and workspace IO.

---

## Guardrails backlog (2026-02-28)

> Theme: reduce sync friction + enrich reload context.
> Full design: `docs/plans/2026-02-28-guardrails-backlog-design.md`

### Sync guardrails

- [ ] **P1: Stop hook periodic sync reminder** — Every N turns, emit `hookSpecificOutput` with a sync nudge directly into agent context (not just EXEC_PACKET.md).
- [ ] **P3: PreCompact staleness flag** — Set `stale_at_compaction: true` and write prominent warning in RELOAD.md when state is >3 turns stale at compaction time.
- [ ] **P4: Smarter nudge.py** — Also fire when staleness > 5 on non-compact session start, not just when objective is null.

### Richer reload

- [ ] **P2: Tasklog excerpt in RELOAD.md** — Include last 5 tasklog entries in RELOAD.md for recent history context.
- [ ] **P5: File content snapshots** — At PreCompact, snapshot first 10 lines of working set files to `derived/file_snapshots.md`.
- [ ] **P6: Directive post-compaction instructions** — Replace "Read STATE.json" suggestion with numbered action checklist in reload.py injection.

### Infrastructure

- [ ] **P7: Error logging** — Replace bare `except: pass` with `log_error()` helper that writes to `.agent-workspace/errors.log`.
- [ ] **P8: Tests for nudge.py** — Cover all branches: no workspace, compact source, objective set, no objective with/without artifacts.
- [ ] **P9: Tests for entire_bridge.py** — Cover detect_entire, write_relay_context, create_checkpoint with mocked subprocess.
- [ ] **P10: Migrate.sh improvements** — Add `--dry-run`, idempotency checks, backup of removed files.
