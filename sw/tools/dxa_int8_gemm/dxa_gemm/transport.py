# SPDX-License-Identifier: Apache-2.0
"""Bound the two model streams and own the model process group until it has exited."""

from dataclasses import dataclass
import os
import selectors
import subprocess
import time

from dxa_process import has_children, supervised


@dataclass(frozen=True)
class Child:
    argv: list
    exit_code: int
    stdout: bytes
    stderr: bytes
    elapsed_ns: int
    failure: str | None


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
    return "model left child processes running" if has_children() else None


def run_child(argv, cwd, fd, timeout):
    # Exec the exact descriptor whose bytes matched the receipt. Never re-open argv[0].
    start = time.monotonic_ns()
    output = [bytearray(), bytearray()]
    with supervised(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=(fd,),
                    executable=f"/proc/self/fd/{fd}", env={"LC_ALL": "C"}) as (process, cancelled):
        failure = _capture(process, output, cancelled, time.monotonic() + timeout)
    if cancelled:
        failure = f"interrupted by signal {cancelled[0]}"
    return Child(argv, process.returncode, bytes(output[0]), bytes(output[1]),
                 time.monotonic_ns() - start, failure)
