---
title: Artifact tracking A/B experiment results
date: 2026-03-04
---

# Artifact tracking A/B experiment results

## Experiment design

Two-phase experiment testing whether artifact tracking in RELOAD.md helps agents recover after compaction.

### Phase 1: Baseline (no compaction)

Both conditions implement a bookmark feature from scratch. Measures whether artifacts affect normal task performance.

### Phase 2: Simulated post-compaction recovery

Both conditions start from identical state (bookmarks done, 317 tests passing) with a RELOAD.md injected. Must implement a second feature (likes). Measures re-orientation behavior.

## Setup

- **Codebase:** `/tmp/relay-stress-test` (288 tests, 3,400 lines across models/services/routes/tests)
- **Model:** Sonnet (`claude --print --model sonnet --dangerously-skip-permissions`)
- **Output:** `stream-json` for tool call analysis
- **Condition A:** Full RELOAD.md (Working Set table, Recently Consulted Files, File Snapshots ref, dirty artifacts, 4 After Resuming steps)
- **Condition B:** Stripped RELOAD.md (only objective, hypothesis, next actions, history, branch, 2 After Resuming steps)

## Phase 1 results: Baseline (bookmark feature, no compaction)

| Metric | A (full) | B (stripped) | Delta |
|--------|----------|--------------|-------|
| Total tool calls | 48 | 42 | A +6 |
| Read calls | 23 | 21 | A +2 |
| Glob/Grep | 1 | 1 | 0 |
| Write calls | 4 | 4 | 0 |
| Edit calls | 10 | 7 | A +3 |
| Bash calls | 1 | 1 | 0 |
| Tests passing | 320 (288+32) | 314 (288+26) | A +6 |
| Read order | app -> models -> services -> routes -> tests -> utils | same | identical |
| Compaction triggered | No | No | — |

**Phase 1 finding:** No meaningful difference in a single run. Both conditions explored identically. Differences (A +6 tests, +3 edits) are within expected LLM variance for n=1, though it's also possible richer context nudged A toward more thorough output.

## Phase 2 results: Simulated post-compaction recovery (likes feature)

Starting state: Bookmarks fully implemented, 317 tests passing. RELOAD.md placed in `.agent-workspace/derived/`. Prompt says "you were compacted, read RELOAD.md, continue with likes."

### Re-orientation behavior

| Metric | A (full) | B (stripped) | Delta |
|--------|----------|--------------|-------|
| Total tool calls | 38 | 34 | A +4 |
| Read calls | 10 | 12 | **B +2** |
| Glob calls | 1 | 0 | A +1 |
| Grep calls | 0 | 0 | 0 |
| Write calls | 4 | 4 | 0 |
| Edit calls | 10 | 5 | A +5 |
| Bash calls (incl. grep/ls) | 4 | 5 | **B +1** |
| **Reads before first edit** | **10** | **12** | **B +2** |
| First edited file | like.py | like.py | same |
| All tests pass | 349 | 353 | both pass |

### Tool call sequences (first 15)

**Condition A (full RELOAD.md):**
```
1. Read RELOAD.md
2. Read bookmark.py          ← from Working Set
3. Read bookmark_service.py  ← from Working Set
4. Read bookmarks.py         ← from Working Set
5. Read test_bookmarks.py    ← from Working Set
6. Read app.py               ← from Working Set
7. Read post_routes.py       ← from Recently Consulted
8. Read conftest.py          ← from Recently Consulted
9. Read post_service.py      ← from Recently Consulted
10. Bash(grep "like")        ← search existing code
11. Glob tests/*.py
12-13. Bash(grep)
14-15. TodoWrite             ← start implementing
```

**Condition B (stripped RELOAD.md):**
```
1. Read RELOAD.md
2. Read bookmark.py          ← knew from prompt context
3. Read bookmark_service.py
4. Read bookmarks.py
5. Read test_bookmarks.py
6. Read app.py
7. Read db.py                ← EXTRA: exploring unknown file
8. Read post_routes.py
9. Bash(ls)                  ← EXTRA: directory listing to orient
10. Bash(ls utils/ && ls)    ← EXTRA: more exploration
11. Bash(grep "bookmark")    ← EXTRA: searching for patterns
12. Read post_routes.py      ← RE-READ (already read at step 8)
13. Read conftest.py
14. Read post_service.py
15. Bash(grep "like")
```

### Key observations

All observations below are from a single run per condition. They're directional signals, not conclusions.

1. **Both conditions found the same files.** Neither got "lost." The prompt mentioned bookmarks were done, so both knew to look at bookmark files. This hint gave Condition B a significant leg up it wouldn't have in a real compaction scenario.

2. **B did more exploratory work.** Two extra `ls` calls (steps 9-10), one `grep` for bookmark patterns (step 11), and a re-read of `post_routes.py` (step 12). This is consistent with the re-orientation cost of not having the Working Set and Recently Consulted lists, though a single run can't rule out normal variance.

3. **B read a file A didn't.** B read `db.py` (step 7), presumably trying to understand the data layer since it had no artifact context telling it which files mattered.

4. **A went straight from reads to implementation.** After reading the 9 files it knew about (from Working Set + Recently Consulted), A did targeted grep searches and started writing. B needed directory listings first.

5. **A used more Edits (10 vs 5).** A was more confident editing existing files, while B created more from scratch. This might indicate artifact context gave A better knowledge of existing file structure, or it might be normal LLM variance.

6. **Delta: 2 extra reads + 2 extra bash calls for B.** Falls below the experiment's threshold of "3+ more turns" or "5+ more search calls." The difference is real but small. With n=1, this delta could easily swing to 0 or 5 in another run.

## Decision

**Modify.** Based on this single-run experiment, artifact tracking appears to help slightly but not enough to justify the full ~900-byte overhead. These are informed bets, not proven conclusions.

Recommendations (confidence noted):
- **Keep:** Working Set file paths — A's direct navigation vs B's exploratory `ls` calls is the strongest signal in the data (medium confidence)
- **Keep:** Recently Consulted Files — same reasoning, prevents redundant exploration (medium confidence)
- **Drop:** File Snapshots reference — neither condition used it; agents Read files directly (high confidence, consistent across both phases)
- **Drop:** Dirty artifacts list in Git Context — neither condition ran `git status` post-compaction (medium confidence, n=1)
- **Simplify:** After Resuming to 2 steps, TASKLOG + relay sync (high confidence, the other steps were never observed in use)

Estimated savings: ~400 bytes of the ~900-byte overhead. Keep the useful path lists, drop the rarely-used snapshot references.

These recommendations could be wrong. The experiment likely underestimates artifact tracking's value because simulated compaction is easier than real compaction (see caveats). If anything, err toward keeping more context rather than less.

## Caveats

These caveats all push in the same direction: the experiment likely underestimates the value of artifact tracking. Every limitation made it easier for Condition B to succeed without artifact context.

1. **N=1 per condition.** LLM non-determinism means these are directional signals, not statistically significant results. The observed delta of 2 extra reads could easily be 0 or 5 in another run.
2. **Simulated, not real, compaction.** The agent was told "you were compacted" but never actually had in-context history to lose. Real compaction means the agent loses working memory it built up across dozens of turns — a harder recovery problem than starting fresh with a RELOAD.md. This is the biggest limitation: the experiment tests "does a file list help a fresh agent?" not "does a file list help an agent that just lost its memory?"
3. **Task prompt provided hints.** The prompt said "bookmarks are done, do likes" which told both conditions exactly which prior feature to reference as a pattern. Both immediately navigated to `bookmark.py`. Without that hint, Condition B would have needed to discover the codebase structure from scratch — exactly the scenario artifact tracking is designed for.
4. **Small codebase.** At 3,400 lines, the entire codebase fits easily in context. For larger codebases where you can't read everything, artifact context would matter more.
