# Seamless State Tracking

> Two-layer system for automatic workspace state updates without agent intervention.

## Problem

The agent rarely updates workspace state (objective, next_actions, open_questions, hypothesis). When it does, `/relay sync` is a blocking operation that consumes a full turn. Staleness builds up, and RELOAD.md becomes stale before compaction hits.

## Design

Two complementary layers:

### Layer 1: Structured Markers (synchronous, zero-latency)

The agent drops HTML comments in normal output:

```
<!-- relay:objective fix the OAuth redirect loop -->
<!-- relay:next add PKCE support to the auth flow -->
<!-- relay:next write integration tests for token refresh -->
<!-- relay:question should we support refresh token rotation? -->
<!-- relay:hypothesis the 401s are caused by clock skew -->
<!-- relay:done -->
```

**Parsing rules:**
- `objective` and `hypothesis` — replace (last one wins within a message)
- `next` — collect all into a new `next_actions` list (replaces, not appends across turns)
- `question` — collect all into a new `open_questions` list (replaces, not appends)
- `done` — set status to `idle`, clear `next_actions`
- All marker-set values tagged `[auto]` so manual overrides are distinguishable
- Parsed in the Stop hook from `last_assistant_message`, applied before pack

**Why replace-per-turn for lists:** The agent's latest message is the current truth. If it says "next: X, next: Y", those are the next actions — not X, Y appended to yesterday's stale list.

### Layer 2: Async LLM Extraction (background, suggest-and-confirm)

Every 5 turns (if no markers were found that turn), spawn a background process to extract state signals from the assistant message.

**Flow:**
1. Stop hook writes `derived/extraction_context.json` (message + current workspace state)
2. Spawns `extract_state.py` as a detached background process
3. `extract_state.py` calls `claude --print --model haiku` with isolation flags, writes result to `derived/pending_suggestions.json`
4. Next Stop hook checks for `pending_suggestions.json`
5. If suggestions differ from current state, writes notification to `derived/notifications.txt` (surfaced by nudge.py on next SessionStart):
   > "Relay suggestion: objective may be 'migrate to OAuth2', next: [add PKCE, write tests]. Run `/relay accept` to apply, or ignore."
6. `/relay accept` applies the suggestions. Suggestions expire after 3 turns.

**Guard rails:**
- Background process has 30s timeout, writes nothing on failure
- Only runs if no markers were found (explicit > inferred)
- Only runs every 5 turns (cost control — ~$0.005/session at 100 turns)
- Suggestions file has a TTL field — ignored if older than 3 turns
- `claude --print` not found → skip silently, log to errors.log
- Only runs on main Stop events (not SubagentStop)

**CLI isolation (required for nested invocation):**
- `--setting-sources local` — prevents inheriting parent session settings/nesting detection
- `--strict-mcp-config` — no MCP server discovery that could conflict with parent
- `--dangerously-skip-permissions` — prevents permission prompts that would hang in background
- `CLAUDECODE` env var stripped, `CLAUDE_NO_TELEMETRY=1` set
- Prompt passed via stdin (not CLI arg) to avoid ARG_MAX limits

### Agent Training

SessionStart hook (nudge.py) injects a brief marker reference so the agent always knows the syntax. ~50 tokens of context.

### Priority Order

Markers > Manual `/relay sync` > LLM suggestions. Explicit always wins.

### Interaction Flow

```
Agent message arrives (Stop hook)
  │
  ├── Has <!-- relay:* --> markers?
  │     YES → Apply markers to state, reset staleness
  │           Skip async extraction
  │     NO  → Continue
  │
  ├── Pending suggestions from previous extraction?
  │     YES, fresh (≤3 turns old) → Write to derived/notifications.txt
  │     YES, stale (>3 turns old) → Delete, ignore
  │     NO  → Continue
  │
  ├── Time for async extraction? (gap ≥ 5 turns since last, no markers this turn, main Stop only)
  │     YES → Spawn background extractor
  │     NO  → Continue
  │
  └── Normal pack proceeds
```

## Data Model

### STATE.json additions

```json
{
  "last_marker_turn": 0,
  "last_extraction_turn": 0
}
```

### derived/pending_suggestions.json

```json
{
  "turn": 42,
  "suggested_at": "2026-03-01T12:00:00",
  "objective": "migrate to OAuth2",
  "next_actions": ["add PKCE support", "write integration tests"],
  "open_questions": ["should we support refresh token rotation?"],
  "hypothesis": null,
  "status": null
}
```

## Implementation

### Files to modify

| File | Changes |
|------|---------|
| `pack.py` | Add `parse_markers()`, `check_pending_suggestions()`, `spawn_extraction()` |
| `extract_state.py` | New script — reads context, calls `claude --print -m haiku`, writes suggestions |
| `commands/accept.py` | New `/relay accept` command to apply pending suggestions |
| `nudge.py` | Add marker syntax reference to SessionStart injection |
| `init_workspace.py` | Add `last_marker_turn`, `last_extraction_turn` to INITIAL_STATE |
| `test_hooks.py` | Tests for marker parsing, suggestion merge, TTL expiry |

### parse_markers(message: str) -> dict

```python
MARKER_RE = re.compile(r"<!--\s*relay:(\w+)\s+(.*?)\s*-->")

def parse_markers(message: str) -> dict:
    """Extract relay markers from assistant message."""
    result = {}
    nexts = []
    questions = []
    for match in MARKER_RE.finditer(message):
        field, value = match.group(1), match.group(2).strip()
        if field == "next":
            nexts.append(value)
        elif field == "question":
            questions.append(value)
        elif field == "done":
            result["status"] = "idle"
            result["next_actions"] = []
        elif field in ("objective", "hypothesis"):
            result[field] = f"[auto] {value}"
    if nexts:
        result["next_actions"] = [f"[auto] {n}" for n in nexts]
    if questions:
        result["open_questions"] = [f"[auto] {q}" for q in questions]
    return result
```

### apply_markers(state: dict, markers: dict)

```python
def apply_markers(state: dict, markers: dict):
    """Apply parsed markers to workspace state."""
    if not markers:
        return False
    wk = state.setdefault("workspace", {})
    for field in ("objective", "hypothesis"):
        if field in markers:
            wk[field] = markers[field]
    if "next_actions" in markers:
        wk["next_actions"] = markers["next_actions"]
    if "open_questions" in markers:
        wk["open_questions"] = markers["open_questions"]
    if "status" in markers:
        wk["status"] = markers["status"]
    return True
```

### extract_state.py

```python
#!/usr/bin/env python3
"""Background state extraction via claude --print."""
import json
import os
import subprocess
import sys
from pathlib import Path
from datetime import datetime

TIMEOUT = 30

def main():
    context_path = Path(sys.argv[1])
    output_path = Path(sys.argv[2])
    turn = int(sys.argv[3])

    ctx = json.loads(context_path.read_text())

    prompt = PROMPT.format(
        message=ctx["message"][:2000],
        state=json.dumps(ctx["workspace"], indent=2),
    )

    try:
        # Isolation flags matching eval-harness pattern
        env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
        env["CLAUDE_NO_TELEMETRY"] = "1"
        cmd = [
            "claude", "--print",
            "--model", "haiku",
            "--setting-sources", "local",
            "--strict-mcp-config",
            "--dangerously-skip-permissions",
        ]
        result = subprocess.run(
            cmd, input=prompt,
            capture_output=True, text=True, timeout=TIMEOUT, env=env,
        )
        if result.returncode != 0:
            return

        parsed = json.loads(result.stdout.strip())
        parsed["turn"] = turn
        parsed["suggested_at"] = datetime.now().isoformat()
        output_path.write_text(json.dumps(parsed, indent=2) + "\n")
    except Exception:
        pass  # background process — fail silently

if __name__ == "__main__":
    main()
```

### /relay accept command

Reads `derived/pending_suggestions.json`, applies each field to workspace state with `[auto]` prefix, deletes the file, resets staleness.

### Nudge injection (nudge.py)

Add to SessionStart hookSpecificOutput:

```
Tip: Drop <!-- relay:objective your goal --> or <!-- relay:next action item -->
in your responses to auto-update workspace state. Supported: objective, next,
question, hypothesis, done.
```

## Testing

- `test_parse_markers`: all field types, multiple markers, empty message, malformed markers
- `test_apply_markers`: replace semantics, list replacement, done clears next_actions
- `test_suggestion_ttl`: fresh suggestions emitted, stale ones deleted
- `test_extraction_skip_when_markers_found`: no background spawn when markers present
- `test_extraction_interval`: only fires every 5 turns
- Integration: `test_markers_reset_staleness`, `test_accept_command`

## Edge Cases

- Agent emits markers AND suggestions are pending → markers win, suggestions discarded
- `claude` CLI not installed → `spawn_extraction` catches FileNotFoundError, logs, continues
- Background process crashes → no suggestions file written, next turn proceeds normally
- Agent runs `/relay sync` manually → overwrites everything, clears pending suggestions
- Multiple `objective` markers in one message → last one wins
- Empty marker value `<!-- relay:objective -->` → ignored (empty string check)

## Known Limitations

- **Markers must be at end of response.** `last_assistant_message` only contains the final text block of the assistant's response. Markers placed before tool calls get cut off. Always drop markers after all tool calls in a response.
- **SubagentStop isolation.** SubagentStop events carry the subagent's response in `last_assistant_message`, not the main conversation's. All marker parsing and extraction is gated to main Stop events only.
- **Stop hook output schema.** Stop hooks only support `decision`/`reason`/`systemMessage` output — not `hookSpecificOutput.additionalContext`. Non-critical notifications are deferred to file (`derived/notifications.txt`) and picked up by nudge.py on the next SessionStart.
- **Compaction prediction.** Uses interval-based math (average gap between compactions + last compaction turn), not absolute turn averages. Minimum interval clamped to 10 turns.
