"""Git history for vault writes. Every write tool goes through `commit_write`."""

import hashlib
import json
import re
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from ark_core import proc
from ark_core.config import Config
from ark_core.paths import resolve_for_write

# Simple global for current operation ID (protected by WRITE_LOCK which serializes all writes)
_current_operation_id: str | None = None
_operation_lock = threading.Lock()


@dataclass
class OperationWrite:
    """Record of a write within an operation."""
    rel_path: str  # Vault-relative path
    tool: str      # Tool name (write/patch/move)
    label: str     # Tool-specific label
    content_hash: str  # SHA256 of content after write


@dataclass
class OperationState:
    """Tracked state for an in-progress operation."""
    operation_id: str
    writes: list[OperationWrite] = field(default_factory=list)
    user_snapshots_saved: set[str] = field(default_factory=set)  # Paths that had user snapshots created

    user_snapshots: set[str] = field(default_factory=set)  # Paths that got user snapshots


# Active operation states (one per operation ID)
_operations: dict[str, OperationState] = {}


def set_operation_id(op_id: str | None) -> None:
    """Set the current operation ID (for in-process connections only)."""
    global _current_operation_id
    with _operation_lock:
        _current_operation_id = op_id
        if op_id and op_id not in _operations:
            _operations[op_id] = OperationState(operation_id=op_id)


def _persist_operation_state(vault: Path, state: OperationState) -> None:
    """Persist operation state to .ark/operations/{op_id}.json for crash recovery."""
    op_dir = vault / ".ark" / "operations"
    op_dir.mkdir(parents=True, exist_ok=True)

    op_file = op_dir / f"{state.operation_id}.json"
    # Convert dataclass to dict, but writes need special handling
    record = {
        "operation_id": state.operation_id,
        "writes": [asdict(w) for w in state.writes],
        "user_snapshots_saved": list(state.user_snapshots_saved),
    }
    with open(op_file, "w") as f:
        json.dump(record, f, indent=2)


def _remove_operation_record(vault: Path, operation_id: str) -> None:
    """Remove persisted operation record after successful finish."""
    op_file = vault / ".ark" / "operations" / f"{operation_id}.json"
    if op_file.exists():
        op_file.unlink()


def recover_incomplete_operations(vault: Path) -> None:
    """Recover incomplete operations from previous sessions (startup recovery).

    Finds operation records in .ark/operations/, verifies content hashes,
    and commits paths that still match as "incomplete turn from last time".
    """
    op_dir = vault / ".ark" / "operations"
    if not op_dir.exists():
        return

    for op_file in op_dir.glob("*.json"):
        try:
            with open(op_file) as f:
                record = json.load(f)

            # Verify each write's content hash
            valid_writes = []
            for write_data in record.get("writes", []):
                rel_path = write_data["rel_path"]
                expected_hash = write_data["content_hash"]
                try:
                    current_hash = _compute_content_hash(vault, rel_path)
                    if current_hash == expected_hash:
                        valid_writes.append(write_data)
                except FileNotFoundError:
                    # File was deleted - skip it
                    pass

            # Commit valid writes as recovered snapshot
            if valid_writes:
                message_lines = ["ark(ark-agent): Incomplete turn from last session", ""]
                for write in valid_writes:
                    message_lines.append(f"{write['tool']} {write['label']}")
                message = "\n".join(message_lines)

                paths = [w["rel_path"] for w in valid_writes]
                with WRITE_LOCK:
                    _commit(vault, message, paths)

        except Exception:
            # If recovery fails for this operation, just continue to the next
            pass
        finally:
            # Remove the operation record file after attempting recovery
            op_file.unlink()


def get_operation_id() -> str | None:
    """Get the current operation ID, if any."""
    with _operation_lock:
        return _current_operation_id


def pause_operation(operation_id: str) -> bool:
    """Check if an operation can be paused.

    Args:
        operation_id: The operation ID to pause.

    Returns:
        True if the operation exists and can be paused.

    This interface is reserved for ticket 05 confirmation pause logic.
    The operation state is preserved when paused.
    """
    with _operation_lock:
        return operation_id in _operations


def resume_operation(operation_id: str) -> bool:
    """Check if a paused operation can be resumed.

    Args:
        operation_id: The operation ID that was paused.

    Returns:
        True if the operation exists and can be resumed.

    This interface is reserved for ticket 05 confirmation pause logic.
    """
    with _operation_lock:
        return operation_id in _operations


def _compute_content_hash(vault: Path, rel_path: str) -> str:
    """Compute SHA256 hash of file content, or "" when the path no longer exists.

    A write may legitimately remove a path: `move` renames its source, and a delete tool would do
    the same. That is recorded as "no content" rather than failing — otherwise every such write
    raises FileNotFoundError while the turn books its hashes, and the whole turn is rolled back.
    """
    path = vault / rel_path
    if not path.exists():
        return ""
    content = path.read_bytes()
    return hashlib.sha256(content).hexdigest()


def finish_operation(vault: Path, operation_id: str, summary: str) -> dict[str, any]:
    """Finish an operation and create a turn commit.

    Creates a single commit with message `ark(ark-agent): <summary first line>`.
    Body lists each write tool call. Files with mismatched content hash are excluded.
    Returns commit SHA and file count.

    Args:
        vault: Path to the vault
        operation_id: The operation ID to finish
        summary: First line becomes commit summary

    Returns:
        {"commit": str, "files": int} or {"commit": None, "files": 0} if no files
    """
    with WRITE_LOCK:
        if operation_id not in _operations:
            raise ToolError(f"Unknown operation: {operation_id}")

        state = _operations[operation_id]

        # Verify content hashes and collect valid writes
        valid_writes: list[OperationWrite] = []
        for write in state.writes:
            try:
                current_hash = _compute_content_hash(vault, write.rel_path)
                if current_hash == write.content_hash:
                    valid_writes.append(write)
            except FileNotFoundError:
                # File was deleted since write - skip it
                pass

        if not valid_writes:
            # Clean up and return
            del _operations[operation_id]
            _remove_operation_record(vault, operation_id)
            return {"commit": None, "files": 0}

        # Build commit message
        first_line = summary.split('\n')[0].strip()
        message_lines = [f"ark(ark-agent): {first_line}", ""]
        for write in valid_writes:
            message_lines.append(f"{write.tool} {write.label}")
        message = "\n".join(message_lines)

        # Commit all valid writes
        paths = [w.rel_path for w in valid_writes]
        _commit(vault, message, paths)

        # Get commit SHA
        sha = _git(vault, "rev-parse", "HEAD").strip()

        # Clean up operation state
        del _operations[operation_id]
        _remove_operation_record(vault, operation_id)

        return {"commit": sha, "files": len(valid_writes)}

# Used for every git call so commits work even when the vault has no git identity.
_GIT = ["git", "-c", "user.name=ark", "-c", "user.email=ark@localhost", "--literal-pathspecs"]


def one_line(value: str, what: str) -> str:
    """`value` stripped; a ToolError if it spans lines (it would break a commit message or frontmatter)."""
    if "\n" in value or "\r" in value:
        raise ToolError(f"{what} must be a single line")
    return value.strip()


def _git(vault: Path, *args: str) -> str:
    out = proc.run([*_GIT, *args], cwd=vault, check=True, capture_output=True)
    return out.stdout.decode("utf-8")


# The SDK runs sync tools on worker threads; one write (or undo) at a time keeps the index,
# the working tree and the commit it makes from interleaving.
WRITE_LOCK = threading.RLock()

# Subject of the commit that saves the user's own uncommitted edits before an Ark write.
# It is the user's work, so `history` and `undo` do not count it as an Ark operation.
SNAPSHOT_RE = re.compile(r"ark\([^)]*\): snapshot ")

REVERT_PENDING = (
    "an undo hit a conflict and the vault is still mid-revert: resolve the conflicted files and run "
    "`git revert --continue`, or run `git revert --abort`, then try again"
)


def head_commit(vault: Path) -> str:
    """The id of the current commit."""
    return _git(vault, "rev-parse", "HEAD").strip()


def revert_in_progress(vault: Path) -> bool:
    """True while a conflicted `git revert` waits for the user."""
    return (vault / _git(vault, "rev-parse", "--git-path", "REVERT_HEAD").strip()).exists()


def _commit(vault: Path, message: str, rels: list[str]) -> None:
    """Commit only `rels`; other files' staged or unstaged changes are left alone."""
    _git(vault, "add", "--", *rels)
    _git(vault, "commit", "-q", "-m", message, "--only", "--", *rels)


def _dirty(vault: Path, rels: list[str]) -> list[str]:
    """The subset of `rels` (plus the origin of a staged rename) with uncommitted changes."""
    entries = _git(vault, "status", "--porcelain", "-z", "--untracked-files=all", "--", *rels).split("\0")
    dirty, i = [], 0
    while i < len(entries) and entries[i]:
        dirty.append(entries[i][3:])
        if entries[i][0] in "RC":  # the next entry is the rename origin
            i += 1
            dirty.append(entries[i])
        i += 1
    return dirty


def _restore(vault: Path, rels: list[str]) -> None:
    """Put `rels` back to their last commit: unstage, undo edits, drop files the write created."""
    proc.run([*_GIT, "reset", "-q", "--", *rels], cwd=vault, capture_output=True)
    for rel in rels:
        in_head = proc.run([*_GIT, "cat-file", "-e", f"HEAD:{rel}"], cwd=vault, capture_output=True)
        if in_head.returncode == 0:
            _git(vault, "checkout", "HEAD", "--", rel)
        else:
            (vault / rel).unlink(missing_ok=True)


def commit_paths(
    config: Config,
    host: str,
    tool: str,
    label: str,
    rels: list[str],
    apply: Callable[[], None],
) -> None:
    """Run one write touching `rels` (vault-relative, already guarded) and commit it.

    Uncommitted changes in `rels` are first saved as a snapshot commit; other files
    are not touched. The commit message is `ark(<host>): <tool> <label>`. Refused while a
    conflicted revert is pending. If the write or its commit fails, `rels` go back to the
    last commit, so a refused call leaves no half-done state.

    When an operation ID is active (in-process only), the write executes but commits
    are deferred until `finish_operation` is called.
    """
    with WRITE_LOCK:
        if revert_in_progress(config.vault):
            raise ToolError(REVERT_PENDING)

        op_id = get_operation_id()

        if op_id:
            # Operation-tracked write: execute but don't commit yet
            # First, check for user modifications and save snapshot if needed
            state = _operations[op_id]
            for rel in rels:
                if rel not in state.user_snapshots_saved:
                    dirty = _dirty(config.vault, [rel])
                    if dirty:
                        try:
                            _commit(config.vault, f"ark({host}): snapshot {rel}", dirty)
                            state.user_snapshots_saved.add(rel)
                        except BaseException:
                            # Only unstage: the user's edits stay in the working tree.
                            proc.run([*_GIT, "reset", "-q", "--", *dirty], cwd=config.vault, capture_output=True)
                            raise

            # Check for hash mismatches on files already written in this operation
            for rel in rels:
                existing_writes = [w for w in state.writes if w.rel_path == rel]
                if existing_writes:
                    # This file was already written in this operation
                    current_hash = _compute_content_hash(config.vault, rel)
                    expected_hash = existing_writes[-1].content_hash
                    if current_hash != expected_hash:
                        raise ToolError(
                            f"Hash mismatch for {rel}: file was modified outside this operation. "
                            f"Expected hash {expected_hash[:8]}..., but found {current_hash[:8]}..."
                        )

            # Now apply the write
            try:
                apply()
                # Record the write with content hash
                for rel in rels:
                    content_hash = _compute_content_hash(config.vault, rel)
                    state.writes.append(
                        OperationWrite(
                            rel_path=rel,
                            tool=tool,
                            label=label,
                            content_hash=content_hash
                        )
                    )
                # Persist operation state for crash recovery
                _persist_operation_state(config.vault, state)
            except BaseException:
                # Restore on failure
                _restore(config.vault, rels)
                raise
        else:
            # Check for conflicts with active operations
            for rel in rels:
                for op_id, state in _operations.items():
                    if any(w.rel_path == rel for w in state.writes):
                        raise ToolError(
                            f"Cannot write {rel}: file is being modified by active operation {op_id}"
                        )

            # Normal write: commit immediately as before
            dirty = _dirty(config.vault, rels)
            if dirty:
                try:
                    _commit(config.vault, f"ark({host}): snapshot {', '.join(dirty)}", dirty)
                except BaseException:
                    # Only unstage: the user's edits stay in the working tree.
                    proc.run([*_GIT, "reset", "-q", "--", *dirty], cwd=config.vault, capture_output=True)
                    raise
            try:
                apply()
                _commit(config.vault, f"ark({host}): {tool} {label}", rels)
            except BaseException:
                _restore(config.vault, rels)
                raise


def commit_write(
    config: Config,
    host: str,
    tool: str,
    path: str,
    apply: Callable[[Path], None],
    check: Callable[[Path], None] | None = None,
) -> None:
    """Run one write: guard the path (outside the vault, readonly dirs), check preconditions, apply the change, commit it.

    `check` runs after the guard and before anything touches the vault; it raises to
    refuse the write. The commit message is `ark(<host>): <tool> <path>`.
    """
    target = resolve_for_write(config.vault, path, config.readonly)
    if check:
        check(target)
    rel = target.relative_to(config.vault.resolve()).as_posix()
    commit_paths(config, host, tool, rel, [rel], lambda: apply(target))
