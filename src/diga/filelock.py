"""Whole-file locks that work on POSIX and on Windows.

POSIX: `fcntl.flock`, as before. Windows has no `fcntl`; there `msvcrt.locking` locks a byte range of an open file through its
descriptor. One byte far beyond any content (offset 2**31 - 2; Windows allows locking past the end of a file) stands for the
whole file, so the lock never blocks another process from *reading* the file (a byte-range lock on Windows would), which the
callers rely on: a holder's line is read by whoever finds the lock taken.

Semantics kept from `fcntl.flock`: a lock is tied to the open file (object or descriptor) that took it; `lock(..., blocking=False)`
raises `OSError` when another process holds it; `unlock` releases it; closing the file releases it too.
"""
from __future__ import annotations

import os
import time

try:
    import fcntl
except ImportError:          # Windows
    fcntl = None
    import msvcrt

_WINDOWS_OFFSET = 2**31 - 2  # one byte past any real content; `msvcrt.locking` takes a C long, so it must fit in 32 bits


def _fd(fh) -> int:
    return fh if isinstance(fh, int) else fh.fileno()


def lock(fh, *, exclusive: bool = True, blocking: bool = True) -> None:
    """Take the lock on the whole file behind `fh` (a file object or a descriptor).

    With `blocking=False`, raise `OSError` at once when the lock is held elsewhere (as `fcntl.flock(..., LOCK_NB)` does)."""
    if fcntl is not None:
        op = (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | (0 if blocking else fcntl.LOCK_NB)
        fcntl.flock(fh, op)
        return
    fd = _fd(fh)
    if not isinstance(fh, int):
        fh.flush()                       # the descriptor's position must not be moved under buffered, unwritten data
    here = os.lseek(fd, 0, os.SEEK_CUR)
    try:
        os.lseek(fd, _WINDOWS_OFFSET, os.SEEK_SET)
        if blocking:
            while True:                  # LK_LOCK gives up after about ten seconds: keep asking, as flock would wait
                try:
                    msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                    return
                except OSError:
                    time.sleep(0.05)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)   # OSError (EACCES/EDEADLK) when held: what the callers catch
    finally:
        os.lseek(fd, here, os.SEEK_SET)


def unlock(fh) -> None:
    """Release the lock taken by `lock` on this open file. Harmless when it was not taken."""
    if fcntl is not None:
        fcntl.flock(fh, fcntl.LOCK_UN)
        return
    fd = _fd(fh)
    if not isinstance(fh, int):
        fh.flush()
    here = os.lseek(fd, 0, os.SEEK_CUR)
    try:
        os.lseek(fd, _WINDOWS_OFFSET, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
    finally:
        os.lseek(fd, here, os.SEEK_SET)
