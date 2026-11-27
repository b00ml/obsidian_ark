"""Tests for operation-tracked writes (ticket 04)."""

import asyncio
import subprocess
from pathlib import Path

import pytest

from ark_core.config import load_config
from ark_core.inprocess import connect_inprocess
from ark_core.server import create_server


def core_server(vault):
    return create_server(load_config(vault / "ark.toml"), recover=False)


@pytest.fixture
def vault(tmp_path):
    """A git-backed vault with one note."""
    v = tmp_path / "vault"
    (v / "test.md").parent.mkdir(parents=True, exist_ok=True)
    (v / "test.md").write_text("# Test\n\nOriginal content.\n", encoding="utf-8")

    import subprocess
    def _git(*args):
        subprocess.run(
            ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args],
            cwd=v, check=True, capture_output=True,
        )
    _git("init", "-q")
    _git("add", "-A")
    _git("commit", "-q", "-m", "initial")

    # Create minimal ark.toml
    (v / "ark.toml").write_text(
        f'vault = "{v.as_posix()}"\n\n[core]\n',
        encoding="utf-8",
    )
    return v


def test_write_with_operation_id_defers_commit(vault: Path):
    """Write with operation ID executes but does not commit immediately."""

    async def run():
        async with connect_inprocess(core_server(vault)) as session:
            # Write with operation ID
            result = await session.call_tool(
                "write",
                {"path": "test.md", "content": "# Test\n\nModified by agent.\n", "mode": "overwrite"},
                meta={"ark/operation": "op-001"}
            )
            assert not result.is_error

            # File should be modified
            assert (vault / "test.md").read_text() == "# Test\n\nModified by agent.\n"

            # But no commit should exist yet
            import subprocess
            log = subprocess.run(
                ["git", "log", "--oneline", "--all"],
                cwd=vault, capture_output=True, text=True, encoding="utf-8", check=True
            )
            commits = [line for line in log.stdout.strip().split('\n') if line]
            assert len(commits) == 1  # Only the initial commit
            assert "initial" in commits[0]

    asyncio.run(run())


def test_move_inside_an_operation_commits_the_rename(vault: Path):
    """`move` deletes its source, so booking the turn's hashes must survive a missing path.

    A move inside an agent turn used to raise FileNotFoundError while the operation recorded the
    content hash of the old path, surfacing to the model as "Error executing tool move".
    """
    (vault / "notes").mkdir()
    (vault / "notes" / "a.md").write_text("# A\n", encoding="utf-8")
    (vault / "b.md").write_text("见 [[notes/a]]\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=vault, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-q", "-m", "notes"],
        cwd=vault, check=True, capture_output=True,
    )

    async def run():
        before = subprocess.run(
            ["git", "rev-list", "--count", "HEAD"], cwd=vault, capture_output=True, text=True, encoding="utf-8", check=True
        ).stdout.strip()
        async with connect_inprocess(core_server(vault)) as session:
            result = await session.call_tool(
                "move",
                {"src": "notes/a.md", "dst": "notes/c.md"},
                meta={"ark/operation": "op-move"},
            )
            assert not result.is_error, result
            assert not (vault / "notes" / "a.md").exists()
            assert (vault / "notes" / "c.md").exists()
            assert (vault / "b.md").read_text(encoding="utf-8") == "见 [[notes/c]]\n"

            finished = session.finish_operation("op-move", "move the note")
            assert finished["commit"] is not None

            after = subprocess.run(
                ["git", "rev-list", "--count", "HEAD"], cwd=vault, capture_output=True, text=True, encoding="utf-8", check=True
            ).stdout.strip()
            assert int(after) == int(before) + 1  # exactly one commit for the turn
            subject = subprocess.run(
                ["git", "log", "-1", "--format=%s"], cwd=vault, capture_output=True, text=True, encoding="utf-8", check=True
            ).stdout
            assert subject.strip() == "ark(ark-agent): move the note"
            # The rename is committed, not left half-applied in the working tree.
            changed = subprocess.run(
                ["git", "show", "--name-only", "--no-renames", "--format=", "HEAD"],
                cwd=vault, capture_output=True, text=True, encoding="utf-8", check=True,
            ).stdout.split()
            assert sorted(changed) == ["b.md", "notes/a.md", "notes/c.md"]
            assert subprocess.run(
                ["git", "status", "--porcelain"], cwd=vault, capture_output=True, text=True, encoding="utf-8", check=True
            ).stdout.strip() == ""

    asyncio.run(run())


def test_finish_operation_creates_turn_commit(vault: Path):
    """Finishing an operation creates a single turn commit with all tracked writes."""

    async def run():
        async with connect_inprocess(core_server(vault)) as session:
            # Write multiple files with operation ID
            result1 = await session.call_tool(
                "write",
                {"path": "file1.md", "content": "content 1", "mode": "create"},
                meta={"ark/operation": "op-002"}
            )
            assert not result1.is_error

            result2 = await session.call_tool(
                "write",
                {"path": "file2.md", "content": "content 2", "mode": "create"},
                meta={"ark/operation": "op-002"}
            )
            assert not result2.is_error

            # Files should exist
            assert (vault / "file1.md").read_text() == "content 1"
            assert (vault / "file2.md").read_text() == "content 2"

            # Finish operation
            result = session.finish_operation("op-002", "test turn")
            assert result["files"] == 2
            assert result["commit"] is not None

            # Should create one commit with both files
            import subprocess
            log = subprocess.run(
                ["git", "log", "--oneline", "--all"],
                cwd=vault, capture_output=True, text=True, encoding="utf-8", check=True
            )
            commits = [line for line in log.stdout.strip().split('\n') if line]
            assert len(commits) == 2  # initial + turn commit
            assert "ark(ark-agent):" in commits[0]
            assert "test turn" in commits[0]

            # Check commit body lists the writes
            msg = subprocess.run(
                ["git", "log", "-1", "--format=%B"],
                cwd=vault, capture_output=True, text=True, encoding="utf-8", check=True
            )
            assert "write file1.md" in msg.stdout
            assert "write file2.md" in msg.stdout

    asyncio.run(run())


def test_user_snapshot_on_first_modification(vault: Path):
    """First operation write to user-modified file creates separate user snapshot."""

    async def run():
        async with connect_inprocess(core_server(vault)) as session:
            # Simulate user modification (edit test.md outside of operation)
            (vault / "test.md").write_text("# Test\n\nUser's changes.\n", encoding="utf-8")

            # Write with operation ID - should create user snapshot first
            result = await session.call_tool(
                "write",
                {"path": "test.md", "content": "# Test\n\nAgent overwrites.\n", "mode": "overwrite"},
                meta={"ark/operation": "op-003"}
            )
            assert not result.is_error

            # Should have created user snapshot
            import subprocess
            log = subprocess.run(
                ["git", "log", "--oneline", "--all"],
                cwd=vault, capture_output=True, text=True, encoding="utf-8", check=True
            )
            commits = [line for line in log.stdout.strip().split('\n') if line]
            assert len(commits) == 2  # initial + user snapshot
            assert "snapshot test.md" in commits[0]

            # Now finish the operation
            turn_result = session.finish_operation("op-003", "agent turn")
            assert turn_result["files"] == 1

            # Should now have 3 commits: initial, user snapshot, turn commit
            log = subprocess.run(
                ["git", "log", "--oneline", "--all"],
                cwd=vault, capture_output=True, text=True, encoding="utf-8", check=True
            )
            commits = [line for line in log.stdout.strip().split('\n') if line]
            assert len(commits) == 3

    asyncio.run(run())


def test_hash_mismatch_error(vault: Path):
    """Writing the same file twice in one operation with different content errors."""

    async def run():
        async with connect_inprocess(core_server(vault)) as session:
            # First write with operation
            result1 = await session.call_tool(
                "write",
                {"path": "hash_test.md", "content": "first", "mode": "create"},
                meta={"ark/operation": "op-004"}
            )
            assert not result1.is_error

            # Modify file outside of operation (simulating external edit)
            (vault / "hash_test.md").write_text("external", encoding="utf-8")

            # Second write to same file should detect hash mismatch and error
            result2 = await session.call_tool(
                "write",
                {"path": "hash_test.md", "content": "second", "mode": "overwrite"},
                meta={"ark/operation": "op-004"}
            )
            assert result2.is_error
            error_msg = str(result2.content).lower()
            assert "hash" in error_msg or "mismatch" in error_msg

    asyncio.run(run())


def test_external_write_conflict(vault: Path):
    """Writing a file from outside an active operation should error."""

    async def run():
        async with connect_inprocess(core_server(vault)) as session:
            # Write with operation
            result1 = await session.call_tool(
                "write",
                {"path": "conflict.md", "content": "op write", "mode": "create"},
                meta={"ark/operation": "op-005"}
            )
            assert not result1.is_error

            # Try to write same file without operation ID (external host)
            result2 = await session.call_tool(
                "write",
                {"path": "conflict.md", "content": "external", "mode": "overwrite"}
            )
            assert result2.is_error
            error_msg = str(result2.content).lower()
            assert "operation" in error_msg or "conflict" in error_msg

    asyncio.run(run())


def test_undo_blocked_during_operation(vault: Path):
    """Calling undo while an operation has uncommitted writes should error."""

    async def run():
        async with connect_inprocess(core_server(vault)) as session:
            # Do a normal write first to create a commit
            result0 = await session.call_tool(
                "write",
                {"path": "first.md", "content": "initial", "mode": "create"}
            )
            assert not result0.is_error

            # Get the commit SHA
            result1 = await session.call_tool("history", {})
            commits = result1.content[0].text.strip().split("\n")
            first_commit = commits[0].split()[0]

            # Write with operation (creates uncommitted write)
            result2 = await session.call_tool(
                "write",
                {"path": "undo_test.md", "content": "content", "mode": "create"},
                meta={"ark/operation": "op-006"}
            )
            assert not result2.is_error

            # Try to undo while operation is active (should block)
            result3 = await session.call_tool("undo", {"commit": first_commit})
            assert result3.is_error
            error_msg = str(result3.content).lower()
            assert "operation" in error_msg or "uncommitted" in error_msg

    asyncio.run(run())


def test_checkpoint_with_operation_id(start_ark):
    """Checkpoint writes with operation ID should be deferred and included in turn commit."""

    async def run():
        ark = start_ark()
        async with connect_inprocess(core_server(ark.vault)) as session:
            # Checkpoint with operation ID (should defer commit)
            result1 = await session.call_tool(
                "checkpoint",
                {"thread": "test-thread", "state_patch": {"当前假设": "initial assumption"}},
                meta={"ark/operation": "op-checkpoint"}
            )
            assert not result1.is_error

            # Should not have committed yet (write deferred)
            result2 = await session.call_tool("history", {})
            commits_text = result2.content[0].text.strip()
            commits = commits_text.split("\n") if commits_text else []
            initial_count = len(commits)

            # Finish operation (should create turn commit including checkpoint)
            finish_result = session.finish_operation("op-checkpoint", "Test turn with checkpoint")
            assert finish_result["commit"] is not None
            assert finish_result["files"] == 1  # The checkpoint file

            # Now history should show turn commit
            result3 = await session.call_tool("history", {})
            commits_after_text = result3.content[0].text.strip()
            commits_after = commits_after_text.split("\n") if commits_after_text else []
            assert len(commits_after) == initial_count + 1, f"Expected {initial_count + 1} commits, got {len(commits_after)}"
            assert "ark(ark-agent)" in commits_after[-1]
            assert "checkpoint" in commits_after[-1]

    asyncio.run(run())


def test_operation_records_persisted(start_ark):
    """Operation writes should be persisted to .ark/ for crash recovery."""

    async def run():
        ark = start_ark()
        vault = ark.vault
        async with connect_inprocess(core_server(vault)) as session:
            # Write with operation ID
            result = await session.call_tool(
                "write",
                {"path": "recovery-test.md", "mode": "create", "content": "test content"},
                meta={"ark/operation": "op-recovery-001"}
            )
            assert not result.is_error

            # Check that operation record file exists in .ark/
            ark_dir = vault / ".ark"
            assert ark_dir.exists()

            # Should have an operation record file (e.g., .ark/operations/op-recovery-001.json)
            op_files = list(ark_dir.glob("operations/*"))
            assert len(op_files) > 0, "Expected operation record file in .ark/operations/"

            # The record should contain the path and hash
            import json
            op_file = op_files[0]
            with open(op_file) as f:
                record = json.load(f)
            assert "writes" in record
            assert len(record["writes"]) == 1
            assert record["writes"][0]["rel_path"] == "recovery-test.md"
            assert "content_hash" in record["writes"][0]

    asyncio.run(run())


def test_startup_recovery(start_ark):
    """Startup recovery commits incomplete operations with matching content hashes."""

    async def run():
        import subprocess
        from ark_core.history import recover_incomplete_operations

        ark = start_ark()
        vault = ark.vault

        def get_commit_count():
            result = subprocess.run(
                ["git", "rev-list", "--count", "HEAD"],
                cwd=vault,
                capture_output=True,
                text=True, encoding="utf-8",
                check=True
            )
            return int(result.stdout.strip())

        def get_latest_commit_message():
            result = subprocess.run(
                ["git", "log", "-1", "--pretty=%B"],
                cwd=vault,
                capture_output=True,
                text=True, encoding="utf-8",
                check=True
            )
            return result.stdout.strip()

        async with connect_inprocess(core_server(vault)) as session:
            # Write with operation ID but don't finish
            result = await session.call_tool(
                "write",
                {"path": "recovery.md", "mode": "create", "content": "test content"},
                meta={"ark/operation": "op-startup-recovery"}
            )
            assert not result.is_error

            # Simulate a crash - operation record should still be persisted
            op_dir = vault / ".ark" / "operations"
            op_files = list(op_dir.glob("*.json"))
            assert len(op_files) == 1, "Operation record should be persisted"

            # Get initial commit count
            initial_count = get_commit_count()

        # Server closed, now "restart" by calling recovery
        recover_incomplete_operations(vault)

        # Verify recovery commit was created
        new_count = get_commit_count()
        assert new_count == initial_count + 1

        # Verify commit message
        message = get_latest_commit_message()
        assert "Incomplete turn from last session" in message
        assert "write recovery.md" in message

        # Verify operation record was cleaned up
        op_files_after = list(op_dir.glob("*.json"))
        assert len(op_files_after) == 0, "Operation record should be removed after recovery"

    asyncio.run(run())





def test_inprocess_connect_does_not_recover_open_operations(start_ark):
    """Reconnecting in-process while a turn is paused must not commit its open operation."""

    async def run():
        import subprocess

        ark = start_ark()
        vault = ark.vault

        def commit_count():
            out = subprocess.run(
                ["git", "rev-list", "--count", "HEAD"], cwd=vault, capture_output=True, text=True, encoding="utf-8", check=True
            ).stdout
            return int(out.strip())

        async with connect_inprocess(core_server(vault)) as session:
            await session.call_tool(
                "write",
                {"path": "paused.md", "mode": "create", "content": "x"},
                meta={"ark/operation": "op-paused"},
            )
        before = commit_count()

        async with connect_inprocess(core_server(vault)):
            pass

        assert commit_count() == before

    asyncio.run(run())


def test_pause_resume_interface(start_ark):
    """Pause/resume interface is available for ticket 05 confirmation logic."""

    async def run():
        from ark_core.history import pause_operation, resume_operation

        ark = start_ark()
        vault = ark.vault

        async with connect_inprocess(core_server(vault)) as session:
            # Write with operation ID
            result = await session.call_tool(
                "write",
                {"path": "pause_test.md", "mode": "create", "content": "test"},
                meta={"ark/operation": "op-pause-test"}
            )
            assert not result.is_error

            # Pause should return True for existing operation
            can_pause = pause_operation("op-pause-test")
            assert can_pause is True

            # Resume should return True for existing operation
            can_resume = resume_operation("op-pause-test")
            assert can_resume is True

            # Both should return False for unknown operation ID
            assert pause_operation("unknown-op") is False
            assert resume_operation("unknown-op") is False

    asyncio.run(run())
