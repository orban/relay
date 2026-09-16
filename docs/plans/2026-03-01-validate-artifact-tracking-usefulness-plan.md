---
title: Validate artifact tracking usefulness
type: experiment
date: 2026-03-01
---

# Validate artifact tracking usefulness

## Problem

Relay's artifact tracking (working set, file snapshots, recently read) consumes ~6.5 KB of post-compaction context. We assumed this helps agents resume after compaction, but never tested it. If the agent finds those files anyway via Glob/Grep, we're wasting context tokens on noise.

## Experiment design

**A/B comparison** across two matched sessions. Same task, same codebase, same compaction point. Only difference: whether RELOAD.md includes artifact context.

### Conditions

**Condition A (full):** Current RELOAD.md with all artifact sections:
- Working Set table (10 rows: ID, Kind, Path)
- File snapshots (first 10 lines of each working set file, ~2.6 KB)
- Recently Consulted Files (up to 20 paths)
- Git Context (dirty artifact list)

**Condition B (stripped):** RELOAD.md with artifact sections removed. Only:
- Objective, Hypothesis, Open Questions, Next Actions
- Recent History (last 5 tasklog entries)
- Git Context (branch only, no file list)
- Post-resumption checklist

### Task

Need a task that:
1. Spans at least one compaction
2. Involves multiple files (so artifact context could matter)
3. Has a clear "did the agent succeed" metric
4. Is reproducible

**Candidate:** The stress test's Phase 4 (add follow feature) or Phase 5 (route registry refactor). Both touch 4-6 files across models/services/routes/tests and have a concrete deliverable (all tests pass). Run each from a checkpoint where the earlier phases are already done.

Alternative: a fresh task on a real codebase — "add a new API endpoint with tests" on the stress test project. More realistic but harder to control.

### Measurements

For each condition, record:

| Metric | What it captures |
|---|---|
| **Turns to re-orient** | How many turns after compaction before the agent makes its first productive edit (not just reading/searching) |
| **Search tool calls** | Count of Glob/Grep/Read calls in the 5 turns after compaction. Higher = agent is hunting for context it lost. |
| **Task completion** | Did the agent finish the task? How many total turns? |
| **First file match** | After compaction, does the agent's first file edit match a file from the working set? (measures whether it "remembered") |
| **Wasted reads** | Files the agent reads post-compaction that it already had in the working set (redundant re-reads) |

### Implementation

#### Step 1: Create the checkpoint

Run the stress test through Phase 3 (all 244 tests passing). Save STATE.json at this point. This is the shared starting state for both conditions.

#### Step 2: Modify reload.py for Condition B

Create a branch `experiment/no-artifacts`. In `reload.py`, strip these sections from RELOAD.md output:
- Working Set table
- File snapshots reference
- Recently Consulted Files
- Git Context file list

Keep everything else identical. This is ~15 lines of code change.

#### Step 3: Run Condition A

From the checkpoint, resume and execute Phase 4 (add follow feature). Let it run through compaction naturally. Record all metrics from the post-compaction turns.

#### Step 4: Run Condition B

Reset to checkpoint. Switch to `experiment/no-artifacts` branch for the plugin. Resume and execute the same Phase 4 task. Record metrics.

#### Step 5: Compare

Side-by-side comparison of metrics. Key question: did Condition B require significantly more search calls or turns to re-orient?

### Decision criteria

- **Keep artifacts** if: Condition B takes 3+ more turns to re-orient, OR makes 5+ more search calls post-compaction, OR fails to complete the task
- **Kill artifacts** if: No meaningful difference, OR Condition B actually performs better (less noise in context)
- **Modify artifacts** if: Mixed results — maybe keep working set paths but drop file snapshots, or vice versa

## Risks

- **Sample size of 1.** Two runs isn't statistically significant. This is directional, not proof. Consider running 3x each if time allows.
- **Task variance.** Even with the same starting point, the agent may take different paths due to LLM non-determinism. Mitigate by using temperature 0 if available, or running multiple trials.
- **Compaction timing.** Compaction triggers at context limits, which vary by message size. The compaction might hit at different points in A vs B, making comparison harder. Mitigate by using a task that naturally spans compaction.

## Estimated effort

- Checkpoint creation: 1 session (~30 min)
- reload.py modification: 15 min
- Running both conditions: 2 sessions (~1 hr each)
- Analysis: 30 min

Total: ~3 hours of hands-on time.
