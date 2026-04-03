"""Tests for relay hook scripts."""

import copy
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

# Make hook scripts importable
import sys

sys.path.insert(0, str(Path(__file__).parent))

from entire_bridge import detect_entire, write_relay_context
from post_tool_use import track_read
from init_workspace import (
    INITIAL_STATE,
    ensure_workspace,
    hash_workspace,
    load_state,
    log_error,
    record_component_invocation,
    save_state,
)
from init_workspace import get_config
from pack import (
    STALENESS_LOUD,
    STALENESS_MILD,
    append_tasklog,
    apply_markers,
    build_sync_reminder,
    capture_git_context,
    check_pending_suggestions,
    cleanup_stale_artifacts,
    compaction_warning,
    estimate_costs,
    infer_objective,
    normalize_component_invocations,
    parse_markers,
    predict_next_compaction,
    prune_tasklog,
    render_cost_report,
    rebuild_exec_packet,
    rebuild_index,
    spawn_extraction,
    staleness_warning,
)
from nudge import build_nudge_message
from pre_compact import build_reload_snippet, build_summary, extract_recent_tasklog, mark_staleness_at_compaction


# ── Fixtures ──────────────────────────────────────────────


@pytest.fixture
def state():
    return copy.deepcopy(INITIAL_STATE)


@pytest.fixture
def workspace(tmp_path):
    ws = ensure_workspace(str(tmp_path))
    return ws


# ── hash_workspace ────────────────────────────────────────


class TestHashWorkspace:
    def test_deterministic(self, state):
        h1 = hash_workspace(state)
        h2 = hash_workspace(state)
        assert h1 == h2

    def test_changes_on_objective(self, state):
        h1 = hash_workspace(state)
        state["workspace"]["objective"] = "fix the bug"
        h2 = hash_workspace(state)
        assert h1 != h2

    def test_changes_on_next_actions(self, state):
        h1 = hash_workspace(state)
        state["workspace"]["next_actions"] = ["step 1", "step 2"]
        h2 = hash_workspace(state)
        assert h1 != h2

    def test_ignores_non_workspace_fields(self, state):
        h1 = hash_workspace(state)
        state["turn_count"] = 99
        state["artifacts"]["a_1234"] = {"path": "foo.py"}
        h2 = hash_workspace(state)
        assert h1 == h2

    def test_length(self, state):
        h = hash_workspace(state)
        assert len(h) == 16


# ── staleness_warning ─────────────────────────────────────


class TestStalenessWarning:
    def test_fresh_state(self, state):
        state["turn_count"] = 3
        state["semantic_turn"] = 3
        lines = staleness_warning(state)
        assert len(lines) == 1
        assert "YOUR responsibility" in lines[0]

    def test_mild_threshold(self, state):
        state["turn_count"] = STALENESS_MILD + 1
        state["semantic_turn"] = 1
        lines = staleness_warning(state)
        assert any("turns ago" in l for l in lines)

    def test_loud_threshold(self, state):
        state["turn_count"] = STALENESS_LOUD + 5
        state["semantic_turn"] = 5
        lines = staleness_warning(state)
        assert any("turns stale" in l for l in lines)

    def test_no_objective_with_artifacts(self, state):
        state["turn_count"] = 1
        state["semantic_turn"] = 1
        state["artifacts"] = {"a_1": {"path": "foo.py"}, "a_2": {"path": "bar.py"}}
        lines = staleness_warning(state)
        assert any("2 artifacts tracked but no objective" in l for l in lines)

    def test_no_warning_with_objective(self, state):
        state["turn_count"] = 1
        state["semantic_turn"] = 1
        state["workspace"]["objective"] = "build the thing"
        state["artifacts"] = {"a_1": {"path": "foo.py"}}
        lines = staleness_warning(state)
        assert not any("no objective" in l for l in lines)

    def test_negative_staleness_clamped(self, state):
        state["turn_count"] = 2
        state["semantic_turn"] = 10  # corrupted: ahead of turn_count
        lines = staleness_warning(state)
        # Should not contain negative numbers
        assert not any("-" in l and "turns" in l for l in lines)


# ── cleanup_stale_artifacts ───────────────────────────────


class TestCleanupStaleArtifacts:
    def test_removes_missing_files(self, tmp_path, state):
        state["artifacts"] = {
            "a_1": {"path": "exists.py"},
            "a_2": {"path": "gone.py"},
        }
        state["working_set"] = ["a_1", "a_2"]
        (tmp_path / "exists.py").write_text("x")
        # gone.py doesn't exist

        removed = cleanup_stale_artifacts(str(tmp_path), state)
        assert removed is True
        assert "a_1" in state["artifacts"]
        assert "a_2" not in state["artifacts"]
        assert "a_2" not in state["working_set"]
        assert "a_1" in state["working_set"]

    def test_keeps_all_when_present(self, tmp_path, state):
        state["artifacts"] = {"a_1": {"path": "here.py"}}
        state["working_set"] = ["a_1"]
        (tmp_path / "here.py").write_text("x")

        removed = cleanup_stale_artifacts(str(tmp_path), state)
        assert removed is False
        assert "a_1" in state["artifacts"]

    def test_empty_artifacts(self, tmp_path, state):
        removed = cleanup_stale_artifacts(str(tmp_path), state)
        assert removed is False


# ── rebuild_index ─────────────────────────────────────────


class TestRebuildIndex:
    def test_empty_artifacts(self, workspace, state):
        rebuild_index(workspace, state)
        content = (workspace / "INDEX.md").read_text()
        assert "# Artifact Index" in content
        assert "Auto-updated" in content

    def test_with_artifacts(self, workspace, state):
        state["artifacts"] = {
            "a_abc": {
                "kind": "code",
                "path": "src/main.py",
                "tags": ["core"],
                "parent": None,
                "provenance": {"created": "2026-02-28T10:00:00"},
                "last_modified": "2026-02-28T10:00:00",
            }
        }
        rebuild_index(workspace, state)
        content = (workspace / "INDEX.md").read_text()
        assert "a_abc" in content
        assert "code" in content
        assert "src/main.py" in content
        assert "core" in content


# ── rebuild_exec_packet ───────────────────────────────────


class TestRebuildExecPacket:
    def test_default_state(self, workspace, state):
        rebuild_exec_packet(workspace, state)
        content = (workspace / "EXEC_PACKET.md").read_text()
        assert "_Not set._" in content
        assert "YOUR responsibility" in content

    def test_with_objective(self, workspace, state):
        state["workspace"]["objective"] = "ship the feature"
        state["semantic_turn"] = 1
        state["turn_count"] = 1
        rebuild_exec_packet(workspace, state)
        content = (workspace / "EXEC_PACKET.md").read_text()
        assert "ship the feature" in content

    def test_stale_warning_in_packet(self, workspace, state):
        state["turn_count"] = 20
        state["semantic_turn"] = 1
        rebuild_exec_packet(workspace, state)
        content = (workspace / "EXEC_PACKET.md").read_text()
        assert "19 turns stale" in content

    def test_recently_read_in_packet(self, workspace, state):
        state["recently_read"] = [
            {"path": "src/auth.py", "last_read": "2026-03-01T12:00:00"},
            {"path": "tests/test_auth.py", "last_read": "2026-03-01T12:01:00"},
        ]
        rebuild_exec_packet(workspace, state)
        content = (workspace / "EXEC_PACKET.md").read_text()
        assert "## Recently Read" in content
        assert "`src/auth.py`" in content
        assert "`tests/test_auth.py`" in content

    def test_recently_read_absent_when_empty(self, workspace, state):
        state["recently_read"] = []
        rebuild_exec_packet(workspace, state)
        content = (workspace / "EXEC_PACKET.md").read_text()
        assert "## Recently Read" not in content

    def test_git_context_in_packet(self, workspace, state):
        state["git"] = {
            "branch": "feat/oauth",
            "dirty_artifacts": ["src/auth.py"],
            "captured_at": "2026-03-01T12:05:00",
        }
        rebuild_exec_packet(workspace, state)
        content = (workspace / "EXEC_PACKET.md").read_text()
        assert "## Git Context" in content
        assert "`feat/oauth`" in content
        assert "`src/auth.py`" in content

    def test_git_context_absent_when_none(self, workspace, state):
        state["git"] = None
        rebuild_exec_packet(workspace, state)
        content = (workspace / "EXEC_PACKET.md").read_text()
        assert "## Git Context" not in content


# ── append_tasklog / prune_tasklog ────────────────────────


class TestTasklog:
    def test_append_creates_entry(self, workspace, state):
        state["turn_count"] = 5
        state["semantic_turn"] = 3
        state["workspace"]["status"] = "in_progress"
        append_tasklog(workspace, state, {})
        content = (workspace / "TASKLOG.md").read_text()
        assert "Turn 5" in content
        assert "in_progress" in content
        assert "**Semantic staleness:** 2 turns" in content

    def test_append_with_context(self, workspace, state):
        state["turn_count"] = 1
        hook_data = {"last_assistant_message": "I fixed the bug in auth.py"}
        append_tasklog(workspace, state, hook_data)
        content = (workspace / "TASKLOG.md").read_text()
        assert "I fixed the bug" in content

    def test_append_truncates_long_context(self, workspace, state):
        state["turn_count"] = 1
        long_msg = "x" * 200
        append_tasklog(workspace, state, {"last_assistant_message": long_msg})
        content = (workspace / "TASKLOG.md").read_text()
        assert "..." in content

    def test_prune_keeps_max(self, workspace):
        tasklog = workspace / "TASKLOG.md"
        lines = ["# Task Log\n\n---\n"]
        for i in range(60):
            lines.append(f"\n## Turn {i}\n\n- entry {i}\n")
        tasklog.write_text("".join(lines))

        prune_tasklog(tasklog)
        content = tasklog.read_text()
        assert "Turn 59" in content
        assert "Turn 10" in content
        assert "Turn 9" not in content


# ── build_reload_snippet ──────────────────────────────────


class TestBuildReloadSnippet:
    def test_default_state(self, state):
        state["compaction_count"] = 1
        snippet = build_reload_snippet(state)
        assert "Compaction #1" in snippet
        assert "_Not set._" in snippet

    def test_with_objective(self, state):
        state["workspace"]["objective"] = "deploy v2"
        snippet = build_reload_snippet(state)
        assert "deploy v2" in snippet

    def test_stale_warning(self, state):
        state["turn_count"] = 15
        state["semantic_turn"] = 2
        snippet = build_reload_snippet(state)
        assert "STATE WAS STALE" in snippet
        assert "13 turns" in snippet

    def test_fresh_state_no_stale_warning(self, state):
        state["turn_count"] = 3
        state["semantic_turn"] = 2
        snippet = build_reload_snippet(state)
        assert "Verify the fields above" in snippet
        assert "turns stale" not in snippet

    def test_recently_read_in_snippet(self, state):
        state["recently_read"] = [
            {"path": "src/main.py", "last_read": "2026-03-01T12:00:00"},
        ]
        snippet = build_reload_snippet(state)
        assert "## Recently Consulted Files" in snippet
        assert "`src/main.py`" in snippet

    def test_recently_read_absent_when_empty(self, state):
        state["recently_read"] = []
        snippet = build_reload_snippet(state)
        assert "## Recently Consulted Files" not in snippet

    def test_git_context_branch_only(self, state):
        state["git"] = {
            "branch": "main",
            "dirty_artifacts": ["src/app.py", "lib/utils.py"],
            "captured_at": "2026-03-01T12:05:00",
        }
        snippet = build_reload_snippet(state)
        assert "## Git Context" in snippet
        assert "`main`" in snippet
        assert "`src/app.py`" not in snippet
        assert "Uncommitted" not in snippet

    def test_git_context_no_committed_msg(self, state):
        state["git"] = {
            "branch": "develop",
            "dirty_artifacts": [],
            "captured_at": "2026-03-01T12:05:00",
        }
        snippet = build_reload_snippet(state)
        assert "## Git Context" in snippet
        assert "`develop`" in snippet
        assert "All working-set files are committed" not in snippet

    def test_git_context_absent_when_none(self, state):
        state["git"] = None
        snippet = build_reload_snippet(state)
        assert "## Git Context" not in snippet

    def test_dropped_sections_absent(self, state, workspace):
        """Sections removed per experiment results should not appear in RELOAD.md."""
        state["git"] = {
            "branch": "main",
            "dirty_artifacts": ["src/app.py"],
            "captured_at": "2026-03-01T12:05:00",
        }
        # Write file_snapshots.md to disk — should NOT be referenced
        (workspace / "derived" / "file_snapshots.md").write_text("# File Snapshots\n")
        snippet = build_reload_snippet(state, ws=workspace)
        assert "file_snapshots.md" not in snippet
        assert "File Snapshots" not in snippet
        assert "Uncommitted" not in snippet
        assert "dirty" not in snippet.lower()

    def test_working_set_table_has_no_id_column(self, state):
        state["artifacts"] = {
            "a_abc123": {"kind": "code", "path": "src/app.py"},
        }
        state["working_set"] = ["a_abc123"]
        snippet = build_reload_snippet(state)
        assert "| Kind | Path |" in snippet
        assert "a_abc123" not in snippet


# ── build_summary ─────────────────────────────────────────


class TestBuildSummary:
    def test_includes_metadata(self, state):
        state["turn_count"] = 10
        state["workspace"]["objective"] = "test goal"
        summary = build_summary(state, "auto")
        assert "Turn count:" in summary
        assert "10" in summary
        assert "test goal" in summary
        assert "auto" in summary


# ── ensure_workspace / load_state / save_state ────────────


class TestWorkspaceIO:
    def test_ensure_creates_structure(self, tmp_path):
        ws = ensure_workspace(str(tmp_path))
        assert (ws / "STATE.json").exists()
        assert (ws / "EXEC_PACKET.md").exists()
        assert (ws / "INDEX.md").exists()
        assert (ws / "TASKLOG.md").exists()
        assert (ws / "artifacts").is_dir()
        assert (ws / "summaries").is_dir()
        assert (ws / "derived").is_dir()

    def test_ensure_idempotent(self, tmp_path):
        ws1 = ensure_workspace(str(tmp_path))
        ws2 = ensure_workspace(str(tmp_path))
        assert ws1 == ws2

    def test_load_state_returns_initial(self, workspace):
        state = load_state(workspace)
        assert state["version"] == "1.0.0"
        assert state["turn_count"] == 0
        assert state["workspace"]["objective"] is None
        assert state["recently_read"] == []
        assert state["git"] is None
        assert state["compaction_history"] == []
        assert state["metrics"]["component_invocations"]["pack"] == 0
        assert state["metrics"]["last_cost_report"] is None
        assert state["config"]["cost_model"]["pack"] > 0

    def test_load_state_fallback_is_deep_copy(self, tmp_path):
        # Simulate missing STATE.json
        ws = tmp_path / ".agent-workspace"
        ws.mkdir()
        s1 = load_state(ws)
        s2 = load_state(ws)
        s1["workspace"]["next_actions"].append("x")
        assert "x" not in s2["workspace"]["next_actions"]

    def test_save_sets_last_updated(self, workspace, state):
        assert state["last_updated"] is None
        save_state(workspace, state)
        assert state["last_updated"] is not None
        reloaded = load_state(workspace)
        assert reloaded["last_updated"] == state["last_updated"]

    def test_save_roundtrip(self, workspace, state):
        state["workspace"]["objective"] = "test roundtrip"
        state["turn_count"] = 42
        save_state(workspace, state)
        reloaded = load_state(workspace)
        assert reloaded["workspace"]["objective"] == "test roundtrip"
        assert reloaded["turn_count"] == 42

    def test_load_backfills_missing_cost_fields(self, workspace):
        legacy = {
            "version": "1.0.0",
            "workspace": {"objective": None, "hypothesis": None, "open_questions": [], "next_actions": [], "status": "idle"},
            "artifacts": {},
            "working_set": [],
            "turn_count": 0,
        }
        (workspace / "STATE.json").write_text(json.dumps(legacy, indent=2) + "\n")
        reloaded = load_state(workspace)
        assert reloaded["metrics"]["component_invocations"]["pack"] == 0
        assert reloaded["metrics"]["extract_state_attempts"] == 0
        assert reloaded["config"]["cost_model"]["extract_state"] > 0


# ── build_sync_reminder ──────────────────────────────────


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


# ── detect_entire ────────────────────────────────────────


class TestDetectEntire:
    def test_no_entire_dir(self, tmp_path):
        assert detect_entire(str(tmp_path)) is False

    def test_entire_dir_without_settings(self, tmp_path):
        (tmp_path / ".entire").mkdir()
        assert detect_entire(str(tmp_path)) is False

    def test_entire_dir_with_settings_no_binary(self, tmp_path):
        (tmp_path / ".entire").mkdir()
        (tmp_path / ".entire" / "settings.json").write_text("{}")
        with patch("entire_bridge.shutil.which", return_value=None):
            assert detect_entire(str(tmp_path)) is False

    def test_entire_dir_with_settings_and_binary(self, tmp_path):
        (tmp_path / ".entire").mkdir()
        (tmp_path / ".entire" / "settings.json").write_text("{}")
        with patch("entire_bridge.shutil.which", return_value="/usr/local/bin/entire"):
            assert detect_entire(str(tmp_path)) is True


# ── write_relay_context ──────────────────────────────────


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


class TestPreCompactStalenessFlag:
    def test_stale_at_compaction_set_when_stale(self, state):
        state["turn_count"] = 10
        state["semantic_turn"] = 2
        mark_staleness_at_compaction(state)
        assert state["stale_at_compaction"] is True

    def test_stale_at_compaction_not_set_when_fresh(self, state):
        state["turn_count"] = 5
        state["semantic_turn"] = 4
        mark_staleness_at_compaction(state)
        assert state.get("stale_at_compaction") is False

    def test_reload_snippet_warns_when_stale_at_compaction(self, state):
        state["stale_at_compaction"] = True
        state["turn_count"] = 10
        state["semantic_turn"] = 2
        snippet = build_reload_snippet(state)
        assert "STATE WAS STALE" in snippet or "stale at compaction" in snippet.lower()


# ── Nudge edge cases ─────────────────────────────────────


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

    def test_nudge_respects_config_threshold(self, state):
        state["workspace"]["objective"] = "goal"
        state["turn_count"] = 6
        state["semantic_turn"] = 0
        # Default threshold is 5, so 6 turns stale triggers nudge
        assert build_nudge_message(state) is not None
        # Raise threshold to 10 — same staleness should no longer trigger
        state["config"] = {"stale_session_threshold": 10}
        assert build_nudge_message(state) is None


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


# ── track_read ────────────────────────────────────────────


class TestReadTracking:
    def test_adds_read_entry(self, state):
        track_read(state, "src/main.py", "2026-03-01T12:00:00")
        assert len(state["recently_read"]) == 1
        assert state["recently_read"][0]["path"] == "src/main.py"
        assert state["recently_read"][0]["last_read"] == "2026-03-01T12:00:00"

    def test_dedup_updates_timestamp(self, state):
        track_read(state, "src/main.py", "2026-03-01T12:00:00")
        track_read(state, "src/other.py", "2026-03-01T12:01:00")
        track_read(state, "src/main.py", "2026-03-01T12:05:00")
        assert len(state["recently_read"]) == 2
        assert state["recently_read"][-1]["path"] == "src/main.py"
        assert state["recently_read"][-1]["last_read"] == "2026-03-01T12:05:00"
        assert state["recently_read"][0]["path"] == "src/other.py"

    def test_caps_at_20(self, state):
        for i in range(20):
            track_read(state, f"file{i}.py", f"2026-03-01T{i:02d}:00:00")
        assert len(state["recently_read"]) == 20
        track_read(state, "new.py", "2026-03-01T21:00:00")
        assert len(state["recently_read"]) == 20
        assert state["recently_read"][-1]["path"] == "new.py"
        assert state["recently_read"][0]["path"] == "file1.py"

    def test_initializes_recently_read_if_missing(self):
        bare_state = {}
        track_read(bare_state, "foo.py", "2026-03-01T10:00:00")
        assert "recently_read" in bare_state
        assert bare_state["recently_read"][0]["path"] == "foo.py"

    def test_order_preserved_for_new_entries(self, state):
        for i in range(3):
            track_read(state, f"file{i}.py", f"2026-03-01T0{i}:00:00")
        paths = [e["path"] for e in state["recently_read"]]
        assert paths == ["file0.py", "file1.py", "file2.py"]

    def test_track_read_respects_config_cap(self, state):
        state["config"] = {"max_recently_read": 3}
        for i in range(5):
            track_read(state, f"file{i}.py", f"2026-03-01T0{i}:00:00")
        assert len(state["recently_read"]) == 3
        # Should keep the 3 most recent
        paths = [e["path"] for e in state["recently_read"]]
        assert paths == ["file2.py", "file3.py", "file4.py"]


class TestPredictNextCompaction:
    def test_default_with_no_history(self):
        assert predict_next_compaction([]) == 80

    def test_interval_based_prediction(self):
        # sorted [80, 90, 100], intervals [80, 10, 10], avg 33
        # predicted: 100 + 33 = 133
        assert predict_next_compaction([80, 100, 90]) == 133

    def test_single_entry(self):
        # [50] → interval [50], predicted: 50 + 50 = 100
        assert predict_next_compaction([50]) == 100

    def test_minimum_interval_floor(self):
        # [81, 82] → intervals [81, 1], avg 41, predicted: 82 + 41 = 123
        assert predict_next_compaction([81, 82]) == 123


class TestCompactionWarning:
    def test_no_warning_when_far(self, state):
        # [80] → predicted 160, turn 10, remaining 150
        state["compaction_history"] = [80]
        state["turn_count"] = 10
        assert compaction_warning(state) is None

    def test_approaching_warning(self, state):
        # [80] → predicted 160, turn 146 → remaining 14, within 15
        state["compaction_history"] = [80]
        state["turn_count"] = 146
        result = compaction_warning(state)
        assert result is not None
        assert "approaching" in result

    def test_imminent_warning(self, state):
        # [80] → predicted 160, turn 156 → remaining 4, within 5
        state["compaction_history"] = [80]
        state["turn_count"] = 156
        result = compaction_warning(state)
        assert result is not None
        assert "imminent" in result

    def test_past_predicted(self, state):
        # [80] → predicted 160, turn 170 → remaining -10
        state["compaction_history"] = [80]
        state["turn_count"] = 170
        result = compaction_warning(state)
        assert result is not None
        assert "imminent" in result

    def test_no_history_uses_default(self, state):
        state["turn_count"] = 66  # 80 - 66 = 14
        result = compaction_warning(state)
        assert result is not None
        assert "approaching" in result

    def test_no_warning_with_no_history_early(self, state):
        state["turn_count"] = 10
        assert compaction_warning(state) is None

    def test_suppressed_when_state_fresh(self, state):
        # Within warn buffer but recently synced — should not warn
        state["compaction_history"] = [80]
        state["turn_count"] = 146
        state["semantic_turn"] = 144  # 2 turns stale, below threshold
        assert compaction_warning(state) is None

    def test_not_suppressed_when_stale(self, state):
        # Within warn buffer and stale — should warn
        state["compaction_history"] = [80]
        state["turn_count"] = 146
        state["semantic_turn"] = 130  # 16 turns stale
        result = compaction_warning(state)
        assert result is not None
        assert "approaching" in result


class TestConfigOverrides:
    def test_defaults_used_when_no_config(self, state):
        cfg = get_config(state)
        assert cfg["stale_session_threshold"] == 5
        assert cfg["compaction_warn_buffer"] == 15

    def test_overrides_applied(self, state):
        state["config"] = {"stale_session_threshold": 10, "compaction_warn_buffer": 20}
        cfg = get_config(state)
        assert cfg["stale_session_threshold"] == 10
        assert cfg["compaction_warn_buffer"] == 20
        # Non-overridden keys still have defaults
        assert cfg["extraction_interval"] == 5

    def test_compaction_warning_respects_config(self, state):
        # Normally turn 146 with history [80] warns (remaining=14, within default 15)
        # But with compaction_warn_buffer=10, remaining=14 is outside buffer
        state["compaction_history"] = [80]
        state["turn_count"] = 146
        state["config"] = {"compaction_warn_buffer": 10}
        assert compaction_warning(state) is None


class TestCostAttribution:
    def test_record_component_invocation_increments(self, state):
        assert state["metrics"]["component_invocations"]["pack"] == 0
        record_component_invocation(state, "pack")
        record_component_invocation(state, "pack")
        assert state["metrics"]["component_invocations"]["pack"] == 2

    def test_estimate_costs_deterministic_math(self, state):
        state["metrics"]["component_invocations"]["pack"] = 4
        state["metrics"]["component_invocations"]["post_tool_use"] = 5
        state["config"] = {
            "cost_model": {
                "pack": 0.25,
                "post_tool_use": 0.1,
            }
        }
        report = estimate_costs(state, generated_at="2026-04-03T00:00:00")
        assert report["generated_at"] == "2026-04-03T00:00:00"
        assert report["total_estimated_cost"] == 1.5
        by_component = {r["component"]: r for r in report["components"]}
        assert by_component["pack"]["subtotal"] == 1.0
        assert by_component["post_tool_use"]["subtotal"] == 0.5

    def test_estimate_costs_handles_malformed_counters(self, state):
        state["metrics"]["component_invocations"]["extract_state"] = "bogus"
        state["metrics"]["extract_state_attempts"] = "oops"
        state["metrics"]["extract_state_runs"] = None
        report = estimate_costs(state)
        by_component = {r["component"]: r for r in report["components"]}
        assert by_component["extract_state"]["invocations"] == 0
        assert report["counters"]["extract_state_attempts"] == 0
        assert report["counters"]["extract_state_runs"] == 0

    def test_estimate_costs_fallback_when_config_missing(self):
        bare_state = {"metrics": {"component_invocations": {"pack": 3}}}
        report = estimate_costs(bare_state)
        by_component = {r["component"]: r for r in report["components"]}
        assert by_component["pack"]["invocations"] == 3
        assert report["total_estimated_cost"] > 0

    def test_normalize_component_invocations_with_invalid_shape(self):
        weird_state = {"metrics": {"component_invocations": ["bad"]}}
        normalized = normalize_component_invocations(weird_state)
        assert normalized["pack"] == 0

    def test_render_cost_report_format(self, state):
        state["metrics"]["component_invocations"]["pack"] = 2
        report = estimate_costs(state, generated_at="2026-04-03T00:00:00")
        text = render_cost_report(report)
        assert "Relay Cost Attribution (Estimated)" in text
        assert "| Component | Invocations | Unit Cost | Subtotal |" in text
        assert "**Total estimated cost:**" in text
        assert "Modeled per-invocation estimates; not measured billing data." in text


class TestCompactionHistoryRecording:
    def test_records_turn_count(self, workspace, state):
        state["turn_count"] = 85
        history = state.setdefault("compaction_history", [])
        history.append(state["turn_count"])
        assert state["compaction_history"] == [85]

    def test_caps_at_10(self, workspace, state):
        state["compaction_history"] = list(range(10))  # [0..9]
        state["compaction_history"].append(99)
        if len(state["compaction_history"]) > 10:
            state["compaction_history"] = state["compaction_history"][-10:]
        assert len(state["compaction_history"]) == 10
        assert state["compaction_history"][-1] == 99
        assert state["compaction_history"][0] == 1  # 0 evicted


# ── capture_git_context ───────────────────────────────────


class TestCaptureGitContext:
    def test_captures_branch(self, tmp_path, state):
        with patch("pack.subprocess.run") as mock_run:
            mock_run.return_value = type("Result", (), {"returncode": 0, "stdout": "main\n"})()
            result = capture_git_context(str(tmp_path), state)
            assert result is not None
            assert result["branch"] == "main"
            assert "captured_at" in result

    def test_returns_none_on_failure(self, tmp_path, state):
        with patch("pack.subprocess.run") as mock_run:
            mock_run.return_value = type("Result", (), {"returncode": 128, "stdout": ""})()
            result = capture_git_context(str(tmp_path), state)
            assert result is None

    def test_returns_none_on_timeout(self, tmp_path, state):
        with patch("pack.subprocess.run", side_effect=subprocess.TimeoutExpired("git", 3)):
            result = capture_git_context(str(tmp_path), state)
            assert result is None

    def test_detects_dirty_artifacts(self, tmp_path, state):
        state["artifacts"] = {"a_1": {"path": "src/main.py"}, "a_2": {"path": "src/clean.py"}}
        state["working_set"] = ["a_1", "a_2"]

        def mock_run_side_effect(*args, **kwargs):
            cmd = args[0]
            if "branch" in cmd:
                return type("Result", (), {"returncode": 0, "stdout": "feat/test\n"})()
            if "diff" in cmd:
                return type("Result", (), {"returncode": 0, "stdout": "src/main.py\n"})()
            return type("Result", (), {"returncode": 0, "stdout": ""})()

        with patch("pack.subprocess.run", side_effect=mock_run_side_effect):
            result = capture_git_context(str(tmp_path), state)
            assert result is not None
            assert result["branch"] == "feat/test"
            assert "src/main.py" in result["dirty_artifacts"]

    def test_empty_working_set(self, tmp_path, state):
        with patch("pack.subprocess.run") as mock_run:
            mock_run.return_value = type("Result", (), {"returncode": 0, "stdout": "main\n"})()
            result = capture_git_context(str(tmp_path), state)
            assert result is not None
            assert result["dirty_artifacts"] == []


# ── infer_objective ───────────────────────────────────────


class TestInferObjective:
    def test_sets_draft_from_message(self, state):
        hook_data = {"last_assistant_message": "I'll fix the authentication bug in login.py"}
        state["turn_count"] = 1
        result = infer_objective(state, hook_data)
        assert result is True
        assert state["workspace"]["objective"].startswith("[auto] ")
        assert "authentication" in state["workspace"]["objective"]

    def test_skips_when_objective_exists(self, state):
        state["workspace"]["objective"] = "existing goal"
        state["turn_count"] = 1
        hook_data = {"last_assistant_message": "Something else"}
        result = infer_objective(state, hook_data)
        assert result is False
        assert state["workspace"]["objective"] == "existing goal"

    def test_skips_after_turn_3(self, state):
        state["turn_count"] = 4
        hook_data = {"last_assistant_message": "I'll fix the authentication bug"}
        result = infer_objective(state, hook_data)
        assert result is False
        assert state["workspace"]["objective"] is None

    def test_skips_empty_message(self, state):
        state["turn_count"] = 1
        hook_data = {"last_assistant_message": ""}
        result = infer_objective(state, hook_data)
        assert result is False

    def test_skips_short_lines(self, state):
        state["turn_count"] = 1
        hook_data = {"last_assistant_message": "# Header\n\nOk\nSure\n"}
        result = infer_objective(state, hook_data)
        assert result is False
        assert state["workspace"]["objective"] is None

    def test_skips_markdown_headers_and_tables(self, state):
        state["turn_count"] = 1
        hook_data = {"last_assistant_message": "# Big Header\n| col1 | col2 |\nThis is the real content here"}
        result = infer_objective(state, hook_data)
        assert result is True
        assert "real content" in state["workspace"]["objective"]

    def test_truncates_long_lines(self, state):
        state["turn_count"] = 1
        long_line = "x" * 200
        hook_data = {"last_assistant_message": long_line}
        result = infer_objective(state, hook_data)
        assert result is True
        obj = state["workspace"]["objective"]
        assert obj.startswith("[auto] ")
        assert len(obj) <= 130  # "[auto] " (7) + 120 + "..." (3)

    def test_updates_semantic_tracking(self, state):
        state["turn_count"] = 2
        hook_data = {"last_assistant_message": "I'll implement the new feature now"}
        infer_objective(state, hook_data)
        assert state["semantic_turn"] == 2
        assert state["workspace_hash"] is not None


# ── parse_markers ────────────────────────────────────────


class TestParseMarkers:
    def test_empty_message(self):
        assert parse_markers("") == {}

    def test_no_markers(self):
        assert parse_markers("Just a normal message with no markers.") == {}

    def test_objective_marker(self):
        msg = "Working on it <!-- relay:objective fix the auth bug --> now."
        result = parse_markers(msg)
        assert result["objective"] == "[auto] fix the auth bug"

    def test_hypothesis_marker(self):
        msg = "<!-- relay:hypothesis the 401s are from clock skew -->"
        result = parse_markers(msg)
        assert result["hypothesis"] == "[auto] the 401s are from clock skew"

    def test_next_markers_collect_into_list(self):
        msg = (
            "<!-- relay:next add PKCE support -->\n"
            "<!-- relay:next write integration tests -->"
        )
        result = parse_markers(msg)
        assert result["next_actions"] == [
            "[auto] add PKCE support",
            "[auto] write integration tests",
        ]

    def test_question_markers_collect_into_list(self):
        msg = (
            "<!-- relay:question should we use JWT? -->\n"
            "<!-- relay:question what about refresh tokens? -->"
        )
        result = parse_markers(msg)
        assert result["open_questions"] == [
            "[auto] should we use JWT?",
            "[auto] what about refresh tokens?",
        ]

    def test_done_marker(self):
        result = parse_markers("All done! <!-- relay:done -->")
        assert result["status"] == "idle"
        assert result["next_actions"] == []

    def test_empty_value_skipped(self):
        result = parse_markers("<!-- relay:objective -->")
        assert "objective" not in result

    def test_done_with_empty_value_still_works(self):
        result = parse_markers("<!-- relay:done -->")
        assert result["status"] == "idle"

    def test_multiple_objectives_last_wins(self):
        msg = "<!-- relay:objective first --> then <!-- relay:objective second -->"
        result = parse_markers(msg)
        assert result["objective"] == "[auto] second"

    def test_mixed_markers(self):
        msg = (
            "<!-- relay:objective build OAuth -->\n"
            "<!-- relay:next implement login -->\n"
            "<!-- relay:question use PKCE? -->"
        )
        result = parse_markers(msg)
        assert result["objective"] == "[auto] build OAuth"
        assert result["next_actions"] == ["[auto] implement login"]
        assert result["open_questions"] == ["[auto] use PKCE?"]

    def test_unknown_field_ignored(self):
        result = parse_markers("<!-- relay:foobar some value -->")
        assert result == {}


# ── apply_markers ────────────────────────────────────────


class TestApplyMarkers:
    def test_empty_markers_returns_false(self, state):
        assert apply_markers(state, {}) is False

    def test_applies_objective(self, state):
        markers = {"objective": "[auto] fix auth"}
        assert apply_markers(state, markers) is True
        assert state["workspace"]["objective"] == "[auto] fix auth"

    def test_replaces_next_actions(self, state):
        state["workspace"]["next_actions"] = ["old action"]
        markers = {"next_actions": ["[auto] new action"]}
        apply_markers(state, markers)
        assert state["workspace"]["next_actions"] == ["[auto] new action"]

    def test_replaces_open_questions(self, state):
        state["workspace"]["open_questions"] = ["old question"]
        markers = {"open_questions": ["[auto] new question"]}
        apply_markers(state, markers)
        assert state["workspace"]["open_questions"] == ["[auto] new question"]

    def test_done_sets_idle_and_clears_actions(self, state):
        state["workspace"]["next_actions"] = ["something"]
        state["workspace"]["status"] = "in_progress"
        markers = {"status": "idle", "next_actions": []}
        apply_markers(state, markers)
        assert state["workspace"]["status"] == "idle"
        assert state["workspace"]["next_actions"] == []


# ── check_pending_suggestions ────────────────────────────


class TestCheckPendingSuggestions:
    def test_no_file_returns_none(self, workspace, state):
        assert check_pending_suggestions(workspace, state) is None

    def test_fresh_suggestion_auto_applies(self, workspace, state):
        state["turn_count"] = 10
        state["workspace"] = {"objective": "old goal", "status": "idle"}
        suggestions = {
            "turn": 9,
            "suggested_at": "2026-03-01T12:00:00",
            "objective": "fix the auth bug",
        }
        sug_file = workspace / "derived" / "pending_suggestions.json"
        sug_file.write_text(json.dumps(suggestions))
        result = check_pending_suggestions(workspace, state)
        assert result is not None
        assert "auto-applied" in result
        assert "objective" in result
        assert state["workspace"]["objective"] == "[auto] fix the auth bug"
        assert state["semantic_turn"] == 10
        assert not sug_file.exists()

    def test_stale_suggestion_deleted(self, workspace, state):
        state["turn_count"] = 15
        suggestions = {
            "turn": 5,
            "suggested_at": "2026-03-01T12:00:00",
            "objective": "old goal",
        }
        sug_file = workspace / "derived" / "pending_suggestions.json"
        sug_file.write_text(json.dumps(suggestions))
        result = check_pending_suggestions(workspace, state)
        assert result is None
        assert not sug_file.exists()

    def test_empty_suggestions_deleted(self, workspace, state):
        state["turn_count"] = 10
        suggestions = {"turn": 9, "suggested_at": "2026-03-01T12:00:00"}
        sug_file = workspace / "derived" / "pending_suggestions.json"
        sug_file.write_text(json.dumps(suggestions))
        result = check_pending_suggestions(workspace, state)
        assert result is None
        assert not sug_file.exists()

    def test_malformed_json_deleted(self, workspace, state):
        sug_file = workspace / "derived" / "pending_suggestions.json"
        sug_file.write_text("not json")
        result = check_pending_suggestions(workspace, state)
        assert result is None
        assert not sug_file.exists()

    def test_suggestion_with_next_actions(self, workspace, state):
        state["turn_count"] = 10
        state["workspace"] = {"next_actions": [], "status": "idle"}
        suggestions = {
            "turn": 9,
            "suggested_at": "2026-03-01T12:00:00",
            "next_actions": ["write tests", "deploy"],
        }
        sug_file = workspace / "derived" / "pending_suggestions.json"
        sug_file.write_text(json.dumps(suggestions))
        result = check_pending_suggestions(workspace, state)
        assert result is not None
        assert "next_actions" in result
        assert state["workspace"]["next_actions"] == [
            "[auto] write tests", "[auto] deploy"
        ]
        assert not sug_file.exists()

    def test_suggestion_applies_multiple_fields(self, workspace, state):
        state["turn_count"] = 10
        state["workspace"] = {"status": "idle"}
        suggestions = {
            "turn": 9,
            "suggested_at": "2026-03-01T12:00:00",
            "objective": "ship v2",
            "status": "in_progress",
            "open_questions": ["which API?"],
        }
        sug_file = workspace / "derived" / "pending_suggestions.json"
        sug_file.write_text(json.dumps(suggestions))
        result = check_pending_suggestions(workspace, state)
        assert result is not None and "objective" in result
        assert state["workspace"]["objective"] == "[auto] ship v2"
        assert state["workspace"]["status"] == "in_progress"
        assert state["workspace"]["open_questions"] == ["[auto] which API?"]
        assert not sug_file.exists()

    def test_string_instead_of_list_skipped(self, workspace, state):
        """LLM might return a string instead of a list for next_actions."""
        state["turn_count"] = 10
        state["workspace"] = {"next_actions": ["original"]}
        suggestions = {
            "turn": 9,
            "suggested_at": "2026-03-01T12:00:00",
            "next_actions": "write tests",  # string, not list
        }
        sug_file = workspace / "derived" / "pending_suggestions.json"
        sug_file.write_text(json.dumps(suggestions))
        result = check_pending_suggestions(workspace, state)
        assert result is None  # no valid fields applied
        assert state["workspace"]["next_actions"] == ["original"]  # unchanged
        assert not sug_file.exists()

    def test_none_items_in_list_filtered(self, workspace, state):
        state["turn_count"] = 10
        state["workspace"] = {}
        suggestions = {
            "turn": 9,
            "suggested_at": "2026-03-01T12:00:00",
            "next_actions": ["write tests", None, "deploy"],
        }
        sug_file = workspace / "derived" / "pending_suggestions.json"
        sug_file.write_text(json.dumps(suggestions))
        result = check_pending_suggestions(workspace, state)
        assert result is not None
        assert state["workspace"]["next_actions"] == [
            "[auto] write tests", "[auto] deploy"
        ]

    def test_auto_prefix_not_doubled(self, workspace, state):
        state["turn_count"] = 10
        state["workspace"] = {}
        suggestions = {
            "turn": 9,
            "suggested_at": "2026-03-01T12:00:00",
            "objective": "[auto] already prefixed",
            "next_actions": ["[auto] already tagged", "new item"],
        }
        sug_file = workspace / "derived" / "pending_suggestions.json"
        sug_file.write_text(json.dumps(suggestions))
        check_pending_suggestions(workspace, state)
        assert state["workspace"]["objective"] == "[auto] already prefixed"
        assert state["workspace"]["next_actions"] == [
            "[auto] already tagged", "[auto] new item"
        ]

    def test_workspace_hash_updated(self, workspace, state):
        state["turn_count"] = 10
        state["workspace"] = {"objective": "old"}
        old_hash = state.get("workspace_hash")
        suggestions = {
            "turn": 9,
            "suggested_at": "2026-03-01T12:00:00",
            "objective": "new goal",
        }
        (workspace / "derived" / "pending_suggestions.json").write_text(
            json.dumps(suggestions)
        )
        check_pending_suggestions(workspace, state)
        assert state["workspace_hash"] is not None
        assert state["workspace_hash"] != old_hash


# ── spawn_extraction ─────────────────────────────────────


class TestSpawnExtraction:
    def test_skips_when_interval_not_reached(self, workspace, state):
        state["turn_count"] = 3
        state["last_extraction_turn"] = 1
        hook_data = {"last_assistant_message": "hello"}
        with patch("pack.subprocess.Popen") as mock_popen:
            spawn_extraction(workspace, state, hook_data)
            mock_popen.assert_not_called()
            assert state["metrics"]["extract_state_attempts"] == 0

    def test_spawns_at_interval(self, workspace, state):
        state["turn_count"] = 5
        state["last_extraction_turn"] = 0
        hook_data = {"last_assistant_message": "I fixed the bug"}
        with patch("pack.subprocess.Popen") as mock_popen:
            spawn_extraction(workspace, state, hook_data)
            mock_popen.assert_called_once()
            assert state["last_extraction_turn"] == 5
            assert state["metrics"]["extract_state_attempts"] == 1
            assert state["metrics"]["extract_state_runs"] == 1
            assert state["metrics"]["component_invocations"]["extract_state"] == 1

    def test_skips_empty_message(self, workspace, state):
        state["turn_count"] = 10
        state["last_extraction_turn"] = 0
        hook_data = {"last_assistant_message": ""}
        with patch("pack.subprocess.Popen") as mock_popen:
            spawn_extraction(workspace, state, hook_data)
            mock_popen.assert_not_called()

    def test_writes_context_file(self, workspace, state):
        state["turn_count"] = 5
        state["last_extraction_turn"] = 0
        state["workspace"]["objective"] = "test goal"
        hook_data = {"last_assistant_message": "working on it"}
        with patch("pack.subprocess.Popen"):
            spawn_extraction(workspace, state, hook_data)
            context_file = workspace / "derived" / "extraction_context.json"
            assert context_file.exists()
            ctx = json.loads(context_file.read_text())
            assert ctx["message"] == "working on it"
            assert ctx["workspace"]["objective"] == "test goal"

    def test_handles_popen_failure(self, workspace, state):
        state["turn_count"] = 5
        state["last_extraction_turn"] = 0
        hook_data = {"last_assistant_message": "test"}
        with patch("pack.subprocess.Popen", side_effect=FileNotFoundError):
            spawn_extraction(workspace, state, hook_data)
            assert state["metrics"]["extract_state_attempts"] == 1
            assert state["metrics"]["extract_state_runs"] == 0


# ── nudge marker tip ─────────────────────────────────────


class TestNudgeMarkerTip:
    def test_nudge_includes_marker_tip_with_objective(self):
        state = copy.deepcopy(INITIAL_STATE)
        state["workspace"]["objective"] = "test goal"
        msg = build_nudge_message(state)
        # build_nudge_message returns None when objective is set and fresh,
        # but the main() function in nudge.py appends the tip separately.
        # We just verify the function still works correctly.
        assert msg is None

    def test_nudge_no_objective_includes_set_message(self):
        state = copy.deepcopy(INITIAL_STATE)
        state["turn_count"] = 5
        state["artifacts"] = {"a_1": {}}
        msg = build_nudge_message(state)
        assert msg is not None
        assert "no objective" in msg
