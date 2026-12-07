"""Run a media subprocess in its own process group (docs/SPEC.md "Worker loop").

argv lists only, never a shell. The child starts a new session, so cancel or
timeout can terminate the whole group (ffmpeg and anything it spawned): TERM,
wait, then KILL. The group ID can be written to a file so a restarted worker
can stop a group left behind by a worker that died.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

TERM_GRACE_S = 5.0
POLL_S = 0.1
STDERR_TAIL = 4000
# What ffmpeg and other tools print when a write fails for lack of space (ENOSPC, EDQUOT).
DISK_FULL_MARKERS = ("no space left on device", "disk quota exceeded")


def says_disk_full(stderr: str) -> bool:
    text = stderr.lower()
    return any(m in text for m in DISK_FULL_MARKERS)


class Cancelled(Exception):
    """The run was cancelled; its process group has exited."""


class Timeout(Exception):
    """The run exceeded its timeout; its process group has exited."""


@dataclass(frozen=True, slots=True)
class Completed:
    returncode: int
    stdout: str
    stderr: str


def _group_alive(pgid: int) -> bool:
    # EPERM: on macOS a group holding only zombies, or a group of another
    # user (the ID was reused); either way nothing we can or should signal.
    try:
        os.killpg(pgid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def terminate_group(pgid: int, grace_s: float = TERM_GRACE_S) -> None:
    """TERM the group, wait up to ``grace_s``, then KILL it."""
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline:
        if not _group_alive(pgid):
            return
        time.sleep(0.05)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def process_start(pid: int) -> str | None:
    """The process's start time as ``ps`` reports it, or None if there is no such process."""
    try:
        res = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = res.stdout.strip()
    return out or None


def stop_recorded_group(pgid_file: Path) -> int | None:
    """Stop the group recorded by ``run(pgid_file=...)`` if its leader is still that process.

    The leader's start time must match, so a group ID reused by another
    process after a crash or reboot is never signalled. Returns the stopped pgid.
    """
    try:
        rec = json.loads(pgid_file.read_text())
        pgid, started = int(rec["pgid"]), rec["started"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if pgid <= 1 or started is None or process_start(pgid) != started:
        return None
    terminate_group(pgid)
    return pgid


def run(
    argv: list[str],
    *,
    timeout_s: float | None = None,
    cancel: threading.Event | None = None,
    pgid_file: Path | None = None,
    cwd: Path | None = None,
) -> Completed:
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        raise TypeError("argv must be a non-empty list of str")
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                start_new_session=True, cwd=cwd)
        pgid = proc.pid  # session leader: pgid == pid
        if pgid_file is not None:
            pgid_file.write_text(json.dumps({"pgid": pgid, "started": process_start(pgid)}))
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        outcome: type[Exception] | None = None
        try:
            while True:
                try:
                    proc.wait(timeout=POLL_S)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if cancel is not None and cancel.is_set():
                    outcome = Cancelled
                    break
                if deadline is not None and time.monotonic() > deadline:
                    outcome = Timeout
                    break
        finally:
            # Always leave no process behind: also children of a finished leader,
            # and everything if we are interrupted (KeyboardInterrupt, ...).
            if outcome is not None or proc.returncode is None:
                terminate_group(pgid)
                proc.wait()
            elif _group_alive(pgid):
                terminate_group(pgid)
            if pgid_file is not None:
                pgid_file.unlink(missing_ok=True)
        if outcome is Cancelled:
            raise Cancelled(f"{argv[0]} cancelled")
        if outcome is Timeout:
            raise Timeout(f"{argv[0]} timed out after {timeout_s:.0f} s")
        out.seek(0)
        err.seek(0)
        return Completed(
            returncode=proc.returncode,
            stdout=out.read().decode("utf-8", "replace"),
            stderr=err.read().decode("utf-8", "replace")[-STDERR_TAIL:],
        )
