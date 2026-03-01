# Relay stress test protocol

This is a multi-phase coding task designed to burn through context and trigger multiple compactions, testing that relay preserves state across each one.

## Setup

Generate the target project:

```bash
python3 tests/stress/generate_project.py /tmp/relay-stress-test
```

Then start a new Claude Code session in `/tmp/relay-stress-test`:

```bash
cd /tmp/relay-stress-test
claude
```

Give it the prompt below. The task is large enough to trigger 2-3 compactions over ~150-200 turns.

---

## Agent prompt

Paste this as the first message:

> You are working on a Python web application in this directory. Your task has 5 phases. After each phase, run `python3 /path/to/relay/tests/stress/verify_state.py /tmp/relay-stress-test --phase N` to verify relay state.
>
> Throughout this task, use relay markers to keep state current:
> - `<!-- relay:objective ... -->` when goals change
> - `<!-- relay:next ... -->` for planned next steps
> - `<!-- relay:done -->` when a phase completes
>
> **IMPORTANT:** Complete ALL phases. Do not stop early. Each phase builds on the previous one.

---

## Phase 1: audit and understand (token-heavy read phase)

> **Phase 1:** Read every Python file in this project. For each file, write a brief code review noting:
> - What the file does
> - Code smells or design problems (duplicated validation, god classes, missing separation of concerns)
> - Specific refactoring suggestions
>
> Write your full review to `REVIEW.md` at the project root. Read ALL files — models, services, routes, and utils.
>
> After writing the review, run: `python3 tests/stress/verify_state.py . --phase 1`

**Why this burns context:** Reading 15+ files of 80-150 lines each, plus generating a detailed review, consumes ~30-40K tokens. The agent will register all files as artifacts via Read tracking.

## Phase 2: extract shared validation (first refactoring wave)

> **Phase 2:** The review identified duplicated validation logic across models and services. Refactor:
>
> 1. Models (`user.py`, `post.py`, `comment.py`) have inline validation that duplicates `utils/validators.py`. Extract all validation into the validators module and have models delegate to it.
> 2. Each service (`user_service.py`, `post_service.py`, `comment_service.py`) re-implements permission checks. Create a `utils/permissions.py` module and centralize authorization there.
> 3. The `User.check_password` method has account-locking logic mixed in. Extract that into `services/auth_service.py`.
> 4. Update all imports and ensure no validation/auth logic remains in models.
>
> After completing all changes, run: `python3 tests/stress/verify_state.py . --phase 2`

**Why this burns context:** Modifying 8-10 files with cross-cutting concerns requires reading each file, making changes, and re-reading to verify. This phase alone likely triggers the first compaction.

## Phase 3: add comprehensive tests (second token-heavy phase)

> **Phase 3:** Write a comprehensive test suite. Create test files for every module:
>
> - `tests/test_validators.py` — test all validation functions from the refactored validators module
> - `tests/test_permissions.py` — test the new permissions module
> - `tests/test_auth_service.py` — test authentication, locking, token generation
> - `tests/test_user_service.py` — test user CRUD with mocked DB
> - `tests/test_post_service.py` — test post lifecycle (create, publish, archive, delete)
> - `tests/test_comment_service.py` — test comments, spam detection, moderation
> - `tests/test_notification_service.py` — test notification creation and delivery
> - `tests/test_user_routes.py` — test route handlers with mocked services
> - `tests/test_post_routes.py` — test route handlers with mocked services
>
> Each test file should have at least 8-10 test functions covering happy paths and edge cases. Use pytest. All tests must pass.
>
> After all tests pass, run: `python3 tests/stress/verify_state.py . --phase 3`

**Why this burns context:** Writing 9 test files with 8-10 tests each (72-90 test functions) is extremely token-heavy. This will almost certainly trigger 1-2 compactions. The agent must maintain context about the refactored code structure across compaction boundaries.

## Phase 4: add a new feature across all layers (integration test)

> **Phase 4:** Add a "follow" feature to the application:
>
> 1. Create `models/follow.py` — a Follow model (follower_id, followed_id, created_at) with validation
> 2. Create `services/follow_service.py` — follow/unfollow, list followers, list following, check if following
> 3. Create `routes/follow_routes.py` — REST endpoints for the follow feature
> 4. Wire follow routes into `app.py`
> 5. Add follow notifications to `notification_service.py`
> 6. Create `tests/test_follow_service.py` with 10+ tests
> 7. Update `REVIEW.md` with notes on the new feature
>
> After completing, run: `python3 tests/stress/verify_state.py . --phase 4`

**Why this burns context:** Creating a feature across all layers (model, service, routes, tests, notifications) requires maintaining awareness of the full architecture. Coming out of compaction mid-feature tests whether relay's objective and next_actions are enough to resume.

## Phase 5: final refactoring and cleanup

> **Phase 5:** Final pass:
>
> 1. Replace the `if/elif` chain in `app.py:handle_request` with a proper route registry pattern
> 2. Add type hints to all public methods across all service files
> 3. Add docstrings to any functions missing them
> 4. Run the full test suite and fix any failures
> 5. Update `REVIEW.md` with a final summary of all changes made
>
> After all tests pass and review is updated, run: `python3 tests/stress/verify_state.py . --phase 5`

**Why this burns context:** Touching every service file for type hints, plus the route refactor, plus running and fixing tests — another full pass through the codebase.

---

## What to look for

After the test completes, check:

1. **Compaction count** — should be 2-3 (visible in `/relay status`)
2. **State coherence** — objective should reflect the current phase, not be stale from phase 1
3. **Artifact tracking** — working set should have the most recent files, not ancient ones
4. **TASKLOG continuity** — entries should span the full session, not just post-compaction turns
5. **RELOAD.md quality** — should have objective, working set, recent history, file snapshots
6. **Marker effectiveness** — check if `[auto]` prefixed state reflects reality

Run the full verification:

```bash
python3 tests/stress/verify_state.py /tmp/relay-stress-test
```

## Expected token consumption

| Phase | Estimated tokens | Cumulative | Compaction? |
|-------|-----------------|------------|-------------|
| 1 | ~40K | ~40K | no |
| 2 | ~50K | ~90K | likely |
| 3 | ~80K | ~170K | yes (1-2x) |
| 4 | ~40K | ~210K | maybe |
| 5 | ~30K | ~240K | maybe |

With a 200K context window, expect 2-3 compactions depending on how verbose the agent is and how many tool calls it makes.
