# SPDX-License-Identifier: Apache-2.0
"""Linux process ownership for serial DXA build and verification commands."""

from contextlib import contextmanager
import ctypes
import os
import signal
import subprocess
import time


def has_children():
    """Include uncollected exits. The calling CLI must own all its children."""
    try:
        os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        return False
    return True


def _drain():
    # Only call after reaping the leader. Collect all completed generations
    # first. Do not spend the deadline reading other processes' stat files.
    deadline = time.monotonic() + 3
    while True:
        if time.monotonic() >= deadline:
            raise RuntimeError("could not drain DXA command descendants")
        try:
            if os.waitpid(-1, os.WNOHANG)[0]:
                continue
        except ChildProcessError:
            return

        # Some Linux builds omit /proc/thread-self/children. A directory
        # entry alone never grants authority. waitpid must confirm each live
        # adopted child. Exclusive ownership prevents PID reuse until reap.
        for name in os.listdir("/proc"):
            if not name.isdecimal() or int(name) <= 1:
                continue
            pid = int(name)
            try:
                if os.waitpid(pid, os.WNOHANG)[0] == 0:
                    os.kill(pid, signal.SIGKILL)
            except (ChildProcessError, ProcessLookupError):
                continue
        if has_children():
            time.sleep(0.01)


def _stop(process):
    # The leader is unreaped, so its process group ID cannot have been recycled.
    if process.returncode is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        except ProcessLookupError:
            pass
        process.wait(timeout=2)

    # A helper can detach from the group or outlive a failed make. The subreaper
    # owns those children. Reap each generation before returning to the caller.
    _drain()


@contextmanager
def supervised(argv, *, stdin=subprocess.DEVNULL, **options):
    """Yield a command and pending signals, then cancel and reap on every exit.

    This is for a standalone, single-threaded Linux CLI. The body waits for the
    process with its own deadline and checks the signals while monitoring I/O.
    """
    # Auto-reaping discards exit status. Popen can then interpret ECHILD as
    # return code zero, including for a compiler which actually exited nonzero.
    if signal.getsignal(signal.SIGCHLD) != signal.SIG_DFL:
        raise RuntimeError("DXA command requires default SIGCHLD disposition")
    if has_children():
        raise RuntimeError("DXA command requires exclusive child ownership")
    libc = ctypes.CDLL(None, use_errno=True)
    get_subreaper, set_subreaper = 37, 36
    previous = ctypes.c_int()
    if libc.prctl(get_subreaper, ctypes.byref(previous), 0, 0, 0) or libc.prctl(set_subreaper, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "cannot set Linux child subreaper")
    signals = []
    handlers = {}
    try:
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            handlers[number] = signal.signal(number, lambda n, frame: signals.append(n))
        with subprocess.Popen(argv, start_new_session=True, stdin=stdin, **options) as process:
            try:
                yield process, signals
            finally:
                _stop(process)
    finally:
        for number, handler in handlers.items():
            signal.signal(number, handler)
        if libc.prctl(set_subreaper, previous.value, 0, 0, 0):
            raise OSError(ctypes.get_errno(), "cannot restore Linux child subreaper")


def run_logged(argv, *, cwd, output, timeout, env=None, pass_fds=()):
    """Retain a combined tool log, including partial output on interruption."""
    deadline = time.monotonic() + timeout
    failure = None
    with output.open("xb") as stream:
        with supervised(argv, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT,
                        pass_fds=pass_fds) as (process, signals):
            while process.poll() is None:
                left = deadline - time.monotonic()
                if left <= 0:
                    failure = f"timed out after {timeout} seconds"
                    break
                if signals:
                    break
                try:
                    process.wait(timeout=min(left, 0.2))
                except subprocess.TimeoutExpired:
                    continue
            if process.returncode is not None and has_children():
                failure = "command left child processes running"
    if signals:
        failure = f"interrupted by signal {signals[0]}"
    return process.returncode, failure
