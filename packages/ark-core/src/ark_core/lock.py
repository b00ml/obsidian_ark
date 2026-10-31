"""Single-instance lock: `<vault>/.ark/core.lock`.

The exclusion comes from an OS file lock held for the life of the process, so the
operating system drops it on any exit, including a hard kill. That makes a stale
lock impossible to mistake for a live one, and there is no pid-liveness check to
get wrong (pid reuse, Windows access rules). The file's JSON content (`pid`, `port`)
only tells a refused second instance who holds the lock.
"""

import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path

if sys.platform == "win32":
    import msvcrt

    # Windows byte-range locks block other processes' reads of the locked bytes,
    # so lock a byte far past the content instead of the content itself.
    _LOCK_OFFSET = 1 << 20

    def _try_lock(fd: int) -> bool:
        os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(fd: int) -> None:
        os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


class InstanceLockedError(Exception):
    """Another Core already holds this vault's lock."""


def _describe_holder(path: Path) -> str:
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        return f"pid {info['pid']}, port {info['port']}"
    except (OSError, ValueError, KeyError):
        return "unknown pid and port"


@contextmanager
def instance_lock(vault: Path, port: int):
    """Hold the vault's lock while the block runs; raise InstanceLockedError if taken."""
    path = vault / ".ark" / "core.lock"
    path.parent.mkdir(exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    try:
        if not _try_lock(fd):
            raise InstanceLockedError(
                f"another Ark Core already serves {vault} ({_describe_holder(path)})"
            )
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, json.dumps({"pid": os.getpid(), "port": port}).encode())
        try:
            yield
        finally:
            os.ftruncate(fd, 0)
            _unlock(fd)
    finally:
        os.close(fd)
