# SPDX-License-Identifier: Apache-2.0
"""Bound the two model streams and own the model process group until it has exited."""

from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
import os
from pathlib import Path
import selectors
import signal
import subprocess
import time

from . import require


@dataclass(frozen=True)
class Child:
    argv: list
    exit_code: int
    stdout: bytes
    stderr: bytes
    elapsed_ns: int
    failure: str | None


@contextmanager
def _guard(cancelled):
    # Adopt orphaned grandchildren so an interrupted launcher can reap the whole group.
    require(not _has_children(), "the standalone launcher requires exclusive ownership of its children")
    libc = ctypes.CDLL(None, use_errno=True)
    get_subreaper, set_subreaper = 37, 36
    previous = ctypes.c_int()
    if libc.prctl(get_subreaper, ctypes.byref(previous), 0, 0, 0) or libc.prctl(set_subreaper, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "Linux child subreaper support is required")
    handlers = {}
    try:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            handlers[sig] = signal.signal(sig, lambda num, frame: cancelled.append(num))
        yield
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
        libc.prctl(set_subreaper, previous.value, 0, 0, 0)


def _has_children():
    try:
        os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        return False
    return True


def _cleanup(process):
    if process.returncode is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=2)
    # A detached descendant can leave the group and still inherit a pipe.
    # Kill only our unreaped children. Subreaper adoption can take several rounds.
    deadline = time.monotonic() + 2
    while _has_children():
        require(time.monotonic() < deadline, "model descendants did not drain")
        for entry in Path("/proc").iterdir():
            if not entry.name.isdecimal():
                continue
            try:
                fields = (entry / "stat").read_bytes().rpartition(b") ")[2].split()
                pid = int(entry.name)
                if int(fields[1]) == os.getpid() and not os.waitpid(pid, os.WNOHANG)[0]:
                    os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, FileNotFoundError, PermissionError, ChildProcessError):
                continue
        time.sleep(0.005)


def _capture(process, output, cancelled, deadline):
    with selectors.DefaultSelector() as streams:
        streams.register(process.stdout, selectors.EVENT_READ, (output[0], 200, "stdout"))
        streams.register(process.stderr, selectors.EVENT_READ, (output[1], 65536, "stderr"))
        while streams.get_map() or process.poll() is None:
            if cancelled:
                return f"interrupted by signal {cancelled[0]}"
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return "model timeout"
            if not streams.get_map():
                try:
                    process.wait(timeout=min(remaining, 0.05))
                except subprocess.TimeoutExpired:
                    pass
                continue
            for key, _ in streams.select(min(remaining, 0.05)):
                data, limit, name = key.data
                piece = os.read(key.fd, limit + 1 - len(data))
                if not piece:
                    streams.unregister(key.fd)
                data.extend(piece)
                if len(data) > limit:
                    return f"model {name} limit exceeded"
    return "model left child processes running" if _has_children() else None


def run_child(argv, cwd, fd, timeout):
    # Exec the exact descriptor whose bytes matched the receipt. Never re-open argv[0].
    start = time.monotonic_ns()
    output = [bytearray(), bytearray()]
    cancelled = []
    with _guard(cancelled):
        with subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, pass_fds=(fd,), start_new_session=True,
                              executable=f"/proc/self/fd/{fd}", env={"LC_ALL": "C"}) as process:
            failure = "capture failed"
            try:
                failure = _capture(process, output, cancelled, time.monotonic() + timeout)
            finally:
                if failure:
                    _cleanup(process)
    if cancelled:
        failure = f"interrupted by signal {cancelled[0]}"
    return Child(argv, process.returncode, bytes(output[0]), bytes(output[1]),
                 time.monotonic_ns() - start, failure)
