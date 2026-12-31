"""Bounded Linux process I/O. Configured CLIs are trusted, not sandboxes."""

import os
import selectors
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from threading import current_thread, main_thread

from .contract import MAX_FRAME, Deadline, Fault


@contextmanager
def _critical():
    # Do not lose the process handle to an interrupt inside Popen or cleanup.
    if current_thread() is not main_thread():
        yield
        return
    postponed = []

    def defer(signum, frame):
        postponed.append(signum)

    old = {sig: signal.signal(sig, defer) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for sig, previous in old.items():
            signal.signal(sig, previous)
        if postponed:
            raise KeyboardInterrupt


def _stop(p):
    # The leader has not been reaped. Its process-group number cannot be recycled.
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        p.wait(timeout=1)
    except subprocess.TimeoutExpired:
        raise Fault("cleanup_failed") from None


def _wait_exit(pid, timer):
    # WNOWAIT keeps the PID reserved until the group is signalled in finally.
    while True:
        timer.left()
        state = os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        if state is not None:
            if state.si_code != os.CLD_EXITED or state.si_status != 0:
                raise Fault("operation_failed")
            return
        time.sleep(min(0.005, timer.left() / 1000))


def _exchange(p, payload, timer, limit):
    left = memoryview(payload)
    answer = bytearray()
    with selectors.DefaultSelector() as poll:
        os.set_blocking(p.stdout.fileno(), False)
        poll.register(p.stdout, selectors.EVENT_READ)
        if left:
            os.set_blocking(p.stdin.fileno(), False)
            poll.register(p.stdin, selectors.EVENT_WRITE)
        else:
            p.stdin.close()
        while poll.get_map():
            for key, _ in poll.select(timer.left() / 1000):
                if key.fileobj is p.stdin:
                    try:
                        left = left[os.write(key.fd, left[:16384]) :]
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        raise Fault("operation_failed") from None
                    if not left:
                        poll.unregister(key.fd)
                        p.stdin.close()
                else:
                    try:
                        chunk = os.read(key.fd, 65536)
                    except BlockingIOError:
                        continue
                    if not chunk:
                        poll.unregister(key.fd)
                    elif len(answer) + len(chunk) > limit:
                        raise Fault("limit")
                    else:
                        answer.extend(chunk)
    _wait_exit(p.pid, timer)
    timer.left()
    return bytes(answer)


def run_child(
    argv: list[str], payload: bytes, timer: Deadline, *, extra=None, limit=MAX_FRAME
) -> bytes:
    if not argv or not os.path.isabs(argv[0]) or len(payload) > MAX_FRAME:
        raise Fault("invalid_request")
    timer.left()
    try:
        with tempfile.TemporaryDirectory(prefix="vox-") as scratch:
            env = {
                "PATH": "/usr/bin:/bin",
                "LANG": "C.UTF-8",
                "HOME": scratch,
                "TMPDIR": scratch,
                "TERM": "dumb",
                "NO_COLOR": "1",
                **(extra or {}),
            }
            p = None
            try:
                with _critical():
                    p = subprocess.Popen(
                        argv,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        env=env,
                        cwd=scratch,
                        bufsize=0,
                        close_fds=True,
                        start_new_session=True,
                    )
                return _exchange(p, payload, timer, limit)
            finally:
                if p is not None:
                    with _critical():
                        try:
                            _stop(p)
                        finally:
                            p.stdin.close()
                            p.stdout.close()
    except (FileNotFoundError, PermissionError):
        raise Fault(
            "unavailable", "Check the absolute executable path and its permissions."
        ) from None
    except (OSError, ValueError):
        raise Fault("operation_failed") from None
