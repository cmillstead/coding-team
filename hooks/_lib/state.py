"""Session state management utilities for Claude Code hooks."""

import copy
import fcntl
import hashlib
import json
import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path


def get_session_id() -> str:
    """Get the current session ID from environment.

    Prefers CLAUDE_CODE_SESSION_ID (the real Claude Code runtime var), then the
    legacy CLAUDE_SESSION_ID / SESSION_ID, then a ppid-derived fallback.
    """
    return (
        os.environ.get("CLAUDE_CODE_SESSION_ID")
        or os.environ.get("CLAUDE_SESSION_ID")
        or os.environ.get("SESSION_ID")
        or f"pid-{os.getppid()}"
    )


def get_state_file(prefix: str) -> Path:
    """Return a session-scoped state file path."""
    session_hash = hashlib.sha256(get_session_id().encode()).hexdigest()[:12]
    return Path(f"/tmp/{prefix}-{session_hash}.json")


def load_state(path: Path, default: dict | None = None) -> dict:
    """Load JSON state from a file, returning default on any error."""
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default or {}


def save_state(path: Path, state: dict) -> None:
    """Write JSON state to a file, ignoring write errors."""
    try:
        path.write_text(json.dumps(state))
    except OSError:
        pass


LOCK_RETRY_SECONDS = 0.05


def _sibling(path: Path, suffix: str) -> Path:
    """The file next to *path* named `<path><suffix>`."""
    return path.with_name(path.name + suffix)


def _take_lock(lock_fd: int, lock_timeout: float) -> bool:
    """Take an exclusive flock on *lock_fd*, retrying until *lock_timeout* seconds passed."""
    deadline = time.monotonic() + lock_timeout
    while True:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(LOCK_RETRY_SECONDS)


def _load_for_update(path: Path, default: dict) -> dict:
    """The dict stored at *path*; a copy of *default* when it is missing or not a JSON dict.

    A file that exists but cannot be read raises OSError: its content is
    unknown, so the caller must not replace it.
    """
    try:
        loaded = json.loads(path.read_text())
    # ValueError: bad JSON or bad UTF-8. RecursionError: JSON nested too deep to parse.
    except (FileNotFoundError, ValueError, RecursionError):
        return copy.deepcopy(default)
    return loaded if isinstance(loaded, dict) else copy.deepcopy(default)


def _replace_atomically(path: Path, state: dict) -> None:
    """Write *state* to a temp file beside *path*, then rename it over *path*."""
    payload = json.dumps(state)
    temp_fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(temp_fd, "w") as handle:
            handle.write(payload)
        os.replace(temp_name, path)
    except BaseException:
        # Not swallowed: the temp file is removed and the error goes on up.
        try:
            os.unlink(temp_name)
        except OSError:
            pass  # already renamed or already gone; the original error matters
        raise


def _record_write_failure(path: Path) -> None:
    """Append the current time to `<path>.write-failed`; best effort.

    The file is created 0600 and never opened through a symlink: a link planted
    at that name must not make this append to, or create, a file elsewhere.
    """
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW
    try:
        failure_fd = os.open(_sibling(path, ".write-failed"), flags, 0o600)
        try:
            os.write(failure_fd, f"{time.time()}\n".encode())
        finally:
            os.close(failure_fd)
    except OSError:
        pass  # nowhere left to record it; update_state still returns False


WRITE_FAILED_MAX_BYTES = 64 * 1024
# More than the longest line `_record_write_failure` writes (a float and a newline).
_WRITE_FAILED_TAIL_BYTES = 256


def _trim_write_failures(path: Path) -> None:
    """Cut `<path>.write-failed` down to its last line once it is over 64 kB; best effort.

    Called with the state lock held, after a write that succeeded. Only the
    newest failure time is ever read, so the older lines are dead weight. The
    file is never opened through a symlink. A writer that could not take the
    lock appends without it: a line it adds between the read and the cut here
    is lost, which takes more than 64 kB of earlier failures to happen at all.
    """
    try:
        failure_fd = os.open(_sibling(path, ".write-failed"), os.O_RDWR | os.O_NOFOLLOW)
    except OSError:
        return  # no failure file (the usual case), or not one to touch
    try:
        size = os.fstat(failure_fd).st_size
        if size <= WRITE_FAILED_MAX_BYTES:
            return
        tail = os.pread(failure_fd, _WRITE_FAILED_TAIL_BYTES, size - _WRITE_FAILED_TAIL_BYTES)
        lines = tail.splitlines()
        os.ftruncate(failure_fd, 0)
        if lines:
            os.pwrite(failure_fd, lines[-1] + b"\n", 0)
    except OSError:
        pass  # the state itself was written; the failure file only stays large
    finally:
        os.close(failure_fd)


def _update_under_lock(path: Path, default: dict, mutate: Callable[[dict], None],
                       lock_timeout: float) -> bool:
    # O_NOFOLLOW: a symlink planted at the lock's name raises OSError here, which
    # the caller treats as "lock not taken"; its target is never opened or created.
    lock_fd = os.open(
        _sibling(path, ".lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600,
    )
    try:
        if not _take_lock(lock_fd, lock_timeout):
            return False
        state = _load_for_update(path, default)
        mutate(state)
        _replace_atomically(path, state)
        _trim_write_failures(path)
        return True
    finally:
        os.close(lock_fd)  # closing the descriptor releases the flock


def update_state(path: Path, default: dict, mutate: Callable[[dict], None],
                 *, lock_timeout: float = 2.0) -> bool:
    """Read-modify-write under an exclusive lock. True if the new state was written.

    The lock is an flock on `<path>.lock`, retried every 50 ms for up to
    *lock_timeout* seconds. With the lock held: load *path* (a copy of
    *default* when it is missing or corrupt), call ``mutate(state)``, write a
    temp file in the same directory and rename it over *path*.

    When the lock is not taken, or anything fails on the way (an OSError, a
    *mutate* that raises, a state that is not JSON-serialisable), *path* is
    left exactly as it was: an unlocked write could put an older snapshot over
    a newer one. One line holding ``time.time()`` is appended to
    `<path>.write-failed` and False is returned.

    Never raises.
    """
    try:
        if _update_under_lock(path, default, mutate, lock_timeout):
            return True
    except Exception:  # noqa: BLE001 — *mutate* is the caller's code and may raise anything; the failure is recorded below.
        pass
    _record_write_failure(path)
    return False


def is_stale(state: dict, max_age: int = 7200) -> bool:
    """Check if state's last_updated timestamp is older than max_age seconds."""
    last_updated = state.get("last_updated")
    if last_updated is None:
        return True
    return (time.time() - last_updated) > max_age
