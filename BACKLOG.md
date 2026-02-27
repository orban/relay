# Backlog

## Deploy workflow

- [ ] `scripts/deploy.sh` — rsync source to `~/.claude/plugins/cache/ryo-marketplace/relay/1.0.0/`, excluding `.git`, `.agent-workspace`, `__pycache__`, `docs`. One command to update the installed plugin after editing source.

## Working set eviction

- [ ] Cap working set size (e.g. 10 most recent artifacts). When a new artifact is added and the set is full, evict the oldest entry. Keeps RELOAD.md and EXEC_PACKET.md from growing unbounded after long sessions.

## TASKLOG pruning

- [ ] Cap TASKLOG.md to last N turns (e.g. 50). On each pack, trim entries older than the cap. Or keep a rolling window: full detail for last 10 turns, one-line summaries for the rest.

## Stale artifact cleanup

- [ ] On pack, check if artifact paths still exist on disk. If a file was deleted, mark the artifact as stale or remove it. Currently artifacts accumulate even for files that no longer exist.

## `/relay forget` command

- [ ] Remove a specific artifact from the working set and optionally from the artifact registry. Useful when you're done with a file and don't want it polluting reload context.

## `/relay objective` command

- [ ] Set or update `workspace.objective` directly: `/relay objective "fix the auth bug"`. Currently there's no way to set it without editing STATE.json by hand.

## Version bump on deploy

- [ ] `scripts/deploy.sh` could auto-increment the patch version in `plugin.json` and update the cache path in `installed_plugins.json` to match. Prevents stale version references.

## Reduce stop hook overhead

- [ ] Pack is running on every Stop and SubagentStop. For short turns that didn't produce any artifacts, skip the full rebuild. Check if any artifacts were modified since `last_pack_turn` before doing work.
