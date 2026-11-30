"""Git history for vault writes. Every write tool goes through `commit_write`."""

import hashlib
import json
import re
import threading
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from ark_core import proc
from ark_core.config import Config
from ark_core.paths import resolve_for_write

_current_operation_id: ContextVar[str | None] = ContextVar("ark_operation_id", default=None)
_current_session_id: ContextVar[str | None] = ContextVar("ark_session_id", default=None)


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
    vault: Path
    host: str = "ark-agent"  # Commit source: ark-agent turns, or plugin:<name> for plugin requests
    writes: list[OperationWrite] = field(default_factory=list)
    user_snapshots_saved: set[str] = field(default_factory=set)  # Paths already checked for pre-operation edits

    user_snapshots: set[str] = field(default_factory=set)  # Paths that got user snapshots


# Active operations outlive an individual MCP request (for confirmation pauses).
_operations: dict[tuple[Path, str], OperationState] = {}


@contextmanager
def operation_scope(vault: Path, op_id: str | None, host: str = "ark-agent", session: str | None = None):
    """Bind ownership at trusted request dispatch; worker threads inherit this context.

    `session` is the chat session a trusted in-process call belongs to (for model budget
    attribution); external callers cannot set it and plugin-owned requests leave it empty.
    """
    if op_id:
        key = (vault.resolve(), op_id)
        with WRITE_LOCK:
            if key not in _operations:
                _operations[key] = OperationState(operation_id=op_id, vault=key[0], host=host)
    token = _current_operation_id.set(op_id)
    session_token = _current_session_id.set(session)
    try:
        yield
    finally:
        _current_operation_id.reset(token)
        _current_session_id.reset(session_token)


def forget_vault_operations(vault: Path) -> None:
    """Drop the vault's active-operation records, once its service is really gone.

    An in-process service shutdown cannot hand its paused operations back to a later
    process, and a stale record must not answer another vault's `pause_operation` probe.
    """
    resolved = vault.resolve()
    with WRITE_LOCK:
        for key in [key for key in _operations if key[0] == resolved]:
            del _operations[key]


def _persist_operation_state(vault: Path, state: OperationState) -> None:
    """Persist operation state to .ark/operations/{op_id}.json for crash recovery."""
    op_dir = vault / ".ark" / "operations"
    op_dir.mkdir(parents=True, exist_ok=True)

    op_file = op_dir / f"{state.operation_id}.json"
    # Convert dataclass to dict, but writes need special handling
    record = {
        "operation_id": state.operation_id,
        "host": state.host,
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
            latest = {write["rel_path"]: write for write in record.get("writes", [])}
            for write_data in latest.values():
                rel_path = write_data["rel_path"]
                expected_hash = write_data["content_hash"]
                try:
                    current_hash = content_hash(vault, rel_path)
                    if current_hash == expected_hash:
                        valid_writes.append(write_data)
                except FileNotFoundError:
                    # File was deleted - skip it
                    pass

            # Commit valid writes as recovered snapshot
            if valid_writes:
                message_lines = [f"ark({record.get('host', 'ark-agent')}): Incomplete turn from last session", ""]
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
    return _current_operation_id.get()


def operation_writes(vault: Path) -> list[str]:
    """The distinct vault-relative paths the current operation has written, sorted; empty
    when no operation is active or nothing was written. A read over the tracked state, so
    a caller inside an operation can answer "did this run write anything" without the
    operation having finished."""
    op_id = _current_operation_id.get()
    if not op_id:
        return []
    return operation_writes_of(vault, op_id)


def operation_writes_of(vault: Path, operation_id: str) -> list[str]:
    """The paths one operation has written so far, by its id rather than by context.

    A tool call runs in the server's task, so the agent that owns the turn cannot see the
    operation through its own context; it asks by id instead. This is an observation, not a
    verdict: a path listed here proves that path was written at some point, never that the
    operation finished, and never that work still running in the background has stopped.
    """
    with WRITE_LOCK:
        state = _operations.get((vault.resolve(), operation_id))
    if state is None:
        return []
    return sorted({write.rel_path for write in state.writes})


def get_session_id() -> str | None:
    """Get the chat session this trusted in-process call belongs to, if any."""
    return _current_session_id.get()


def pause_operation(operation_id: str) -> bool:
    """Check if an operation can be paused.

    Args:
        operation_id: The operation ID to pause.

    Returns:
        True if the operation exists and can be paused.

    This interface is reserved for ticket 05 confirmation pause logic.
    The operation state is preserved when paused.
    """
    with WRITE_LOCK:
        return any(state.operation_id == operation_id for state in _operations.values())


def resume_operation(operation_id: str) -> bool:
    """Check if a paused operation can be resumed.

    Args:
        operation_id: The operation ID that was paused.

    Returns:
        True if the operation exists and can be resumed.

    This interface is reserved for ticket 05 confirmation pause logic.
    """
    return pause_operation(operation_id)


def content_hash(vault: Path, rel_path: str) -> str:
    """SHA-256 of the file's raw bytes, or "" when the path no longer exists.

    The one definition of a note's content hash: `read` publishes it in `_meta.content_hash`
    and writes compare it against `expected_hash`. Hashing the raw bytes rather than the
    decoded text keeps every caller's answer identical.

    A write may legitimately remove a path: `move` renames its source, and a delete tool would do
    the same. That is recorded as "no content" rather than failing — otherwise every such write
    raises FileNotFoundError while the turn books its hashes, and the whole turn is rolled back.
    """
    path = vault / rel_path
    if not path.exists():
        return ""
    content = path.read_bytes()
    return hashlib.sha256(content).hexdigest()


# The stable, machine-checkable prefix of a concurrency refusal. A host (or the agent that read
# `_meta.content_hash` a moment ago) keys off it to tell "the note changed under me" apart from
# "I searched for the wrong words", which is a different fix.
CONTENT_CONFLICT = "VAULT_CONTENT_CONFLICT:"
HASH_HEAD = 8


def verify_expected_hash(vault: Path, rel_path: str, expected: str | None) -> None:
    """Refuse with `VAULT_CONTENT_CONFLICT:` unless `rel_path` still hashes to `expected`.

    Must be called inside `WRITE_LOCK`, before anything locates or touches the file: that is
    what makes the comparison hold for the write it guards. A no-op when `expected` is empty,
    which is how every caller stays backward compatible.
    """
    if not expected:
        return
    current = content_hash(vault, rel_path)
    if current == expected:
        return
    if not current:
        raise ToolError(
            f"{CONTENT_CONFLICT} expected content hash {expected[:HASH_HEAD]}..., but {rel_path} does not "
            f"exist now. Read the note again before writing, and drop `expected_hash` if it is meant to "
            f"be created."
        )
    raise ToolError(
        f"{CONTENT_CONFLICT} expected content hash {expected[:HASH_HEAD]}..., but the note's current hash is "
        f"{current[:HASH_HEAD]}...: it changed since you read it. Read {rel_path} again to see the note as it "
        f"is now, then retry with the `content_hash` that read returns."
    )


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
        key = (vault.resolve(), operation_id)
        if key not in _operations:
            raise ToolError(f"Unknown operation: {operation_id}")

        state = _operations[key]

        # Verify content hashes and collect valid writes
        valid_writes: list[OperationWrite] = []
        latest = {write.rel_path: write for write in state.writes}
        for write in latest.values():
            try:
                current_hash = content_hash(vault, write.rel_path)
                if current_hash == write.content_hash:
                    valid_writes.append(write)
            except FileNotFoundError:
                # File was deleted since write - skip it
                pass

        if not valid_writes:
            # Clean up and return
            del _operations[key]
            _remove_operation_record(vault, operation_id)
            return {"commit": None, "files": 0}

        # Build commit message
        first_line = summary.split('\n')[0].strip()
        message_lines = [f"ark({state.host}): {first_line}", ""]
        for write in valid_writes:
            message_lines.append(f"{write.tool} {write.label}")
        message = "\n".join(message_lines)

        # Commit all valid writes
        paths = [w.rel_path for w in valid_writes]
        _commit(vault, message, paths)

        # Get commit SHA
        sha = _git(vault, "rev-parse", "HEAD").strip()

        # Clean up operation state
        del _operations[key]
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
    staged = _stageable(vault, rels)
    if not staged:
        return
    _git(vault, "add", "--", *staged)
    _git(vault, "commit", "-q", "-m", message, "--only", "--", *staged)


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


def _tracked(vault: Path, rels: list[str]) -> set[str]:
    """The subset of `rels` git already knows: in the index, or in the last commit.

    A write's file set may name a file that ends up neither on disk nor in the index — a
    migration that found nothing to move, say. `git add` refuses such a pathspec outright
    ("did not match any files") and would fail the whole commit around it, so the set handed
    to git is narrowed to what git can actually act on. Nothing is lost: a path in neither
    place has no change to commit.
    """
    out = proc.run(
        [*_GIT, "ls-files", "-z", "--", *rels], cwd=vault, capture_output=True
    ).stdout.decode("utf-8", "surrogateescape")
    return {item for item in out.split("\0") if item}


def _stageable(vault: Path, rels: list[str]) -> list[str]:
    """`rels` minus the paths git can neither add nor commit (see `_tracked`)."""
    known = _tracked(vault, rels)
    return [rel for rel in rels if rel in known or (vault / rel).exists()]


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
    precheck: Callable[[], None] | None = None,
) -> None:
    """Run one write touching `rels` (vault-relative, already guarded) and commit it.

    Uncommitted changes in `rels` are first saved as a snapshot commit; other files
    are not touched. The commit message is `ark(<host>): <tool> <label>`. Refused while a
    conflicted revert is pending. If the write or its commit fails, `rels` go back to the
    last commit, so a refused call leaves no half-done state.

    `precheck` refuses the write too, but from *inside* `WRITE_LOCK` and before any snapshot,
    transform or byte is touched. That is the only place a precondition can be held against
    the file the write will actually land on: a check run outside this lock can pass, another
    writer can slip in, and the write then lands on content the check never saw.

    When an operation ID is active (in-process only), the write executes but commits
    are deferred until `finish_operation` is called.
    """
    with WRITE_LOCK:
        if revert_in_progress(config.vault):
            raise ToolError(REVERT_PENDING)

        if precheck:
            precheck()

        op_id = get_operation_id()

        # A paused turn still owns its writes. Check every caller before taking a
        # user snapshot, otherwise another turn would commit and overwrite them.
        for rel in rels:
            for owner in _operations.values():
                if (
                    owner.vault == config.vault.resolve()
                    and owner.operation_id != op_id
                    and any(w.rel_path == rel for w in owner.writes)
                ):
                    raise ToolError(
                        f"Cannot write {rel}: file is being modified by active operation {owner.operation_id}"
                    )

        if op_id:
            # Operation-tracked write: execute but don't commit yet
            state = _operations[(config.vault.resolve(), op_id)]

            # Validate before snapshotting: later user edits must never become
            # part of this operation's own write history.
            latest = {write.rel_path: write for write in state.writes}
            for rel in rels:
                if rel in latest:
                    current_hash = content_hash(config.vault, rel)
                    expected_hash = latest[rel].content_hash
                    if current_hash != expected_hash:
                        raise ToolError(
                            f"Hash mismatch for {rel}: file was modified outside this operation. "
                            f"Expected hash {expected_hash[:8]}..., but found {current_hash[:8]}..."
                        )

            # Only the first access may snapshot existing user edits. Subsequent
            # dirty content belongs to this operation and stays uncommitted.
            for rel in rels:
                if rel not in state.user_snapshots_saved:
                    dirty = _dirty(config.vault, [rel])
                    if dirty:
                        try:
                            _commit(config.vault, f"ark({host}): snapshot {rel}", dirty)
                        except BaseException:
                            # Only unstage: the user's edits stay in the working tree.
                            proc.run([*_GIT, "reset", "-q", "--", *dirty], cwd=config.vault, capture_output=True)
                            raise
                    state.user_snapshots_saved.add(rel)

            # Now apply the write
            try:
                apply()
                # Record the write with content hash
                for rel in rels:
                    state.writes.append(
                        OperationWrite(
                            rel_path=rel,
                            tool=tool,
                            label=label,
                            content_hash=content_hash(config.vault, rel)
                        )
                    )
                # Persist operation state for crash recovery
                _persist_operation_state(config.vault, state)
            except BaseException:
                # Restore on failure
                _restore(config.vault, rels)
                raise
        else:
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
    expected_hash: str | None = None,
) -> None:
    """Run one write: guard the path (outside the vault, readonly dirs), check preconditions, apply the change, commit it.

    `check` runs after the guard and, like `expected_hash`, inside `WRITE_LOCK` before anything
    touches the vault; it raises to refuse the write. The commit message is
    `ark(<host>): <tool> <path>`.

    `expected_hash`, when given, is the `content_hash` of a previous `read`: if the note's bytes
    no longer hash to it, the write is refused with `VAULT_CONTENT_CONFLICT:` and nothing is
    written — so it must be answered before `check` can report a `find`/`heading` miss that the
    concurrent edit actually caused.
    """
    target = resolve_for_write(config.vault, path, config.readonly)
    rel = target.relative_to(config.vault.resolve()).as_posix()

    def precheck() -> None:
        verify_expected_hash(config.vault, rel, expected_hash)
        if check:
            check(target)

    commit_paths(config, host, tool, rel, [rel], lambda: apply(target), precheck)
