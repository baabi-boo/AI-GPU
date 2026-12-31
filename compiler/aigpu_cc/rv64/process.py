# SPDX-License-Identifier: Apache-2.0
"""Bounded external tools with byte-preserving diagnostics and isolated job directories."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

from ..ir import InvalidIR
from ..ir.types import integer


class InvocationError(RuntimeError):
    """Build or simulator invocation failed before its outputs could be accepted."""

    def __init__(self, role: str, reason: str, transcript: bytes):
        self.role = role
        self.reason = reason
        self.transcript = transcript
        tail = transcript[-4096:].decode("utf-8", errors="replace").strip()
        detail = f"\n{tail}" if tail else ""
        super().__init__(f"{role}: {reason}{detail}")


@dataclass(frozen=True, slots=True)
class Deadline:
    end: float

    @classmethod
    def after(cls, seconds: int) -> Deadline:
        return cls(time.monotonic() + integer(seconds, "tool timeout", 1, 86_400))

    def remaining(self, role: str) -> float:
        left = self.end - time.monotonic()
        if left <= 0:
            raise InvocationError(role, "deadline expired before launch", b"")
        return left


def _tail(output, limit: int) -> bytes:
    size = output.seek(0, os.SEEK_END)
    output.seek(max(0, size - limit))
    return output.read(limit)


def environment() -> dict[str, str]:
    # All compilation switches come from the configured tree and the selected
    # recipe. In particular no inherited Make flags or Vortex options participate.
    return {
        "PATH": os.environ.get("PATH", os.defpath),
        "LC_ALL": "C",
        "TZ": "UTC",
        "PYTHONDONTWRITEBYTECODE": "1",
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
    }


def invoke(role: str, command: tuple[str, ...], directory: Path, deadline: Deadline, *,
           stdin: bytes = b"", extra: dict[str, str] | None = None,
           limit: int = 4 << 20) -> bytes:
    """One invocation, no shell, retry, or reading outputs after a nonzero exit."""
    integer(limit, "diagnostic limit", 4096, 64 << 20)
    if type(command) is not tuple or not command or any(type(arg) is not str for arg in command):
        raise InvalidIR("expected an executable argument vector")
    env = environment()
    env.update(extra or {})
    with tempfile.TemporaryFile() as output:
        deadline.remaining(role)
        try:
            child = subprocess.Popen(command, env=env, cwd=directory, stdin=subprocess.PIPE,
                                     stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            raise InvocationError(role, f"cannot start {command[0]}: {exc}", b"") from exc
        with child:
            try:
                child.communicate(input=stdin, timeout=deadline.remaining(role))
            except BaseException as exc:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.communicate()
                if isinstance(exc, (subprocess.TimeoutExpired, InvocationError)):
                    raise InvocationError(role, "wall deadline exceeded", _tail(output, limit)) from exc
                raise
        if child.returncode != 0:
            raise InvocationError(role, f"exit status {child.returncode}", _tail(output, limit))
        if output.seek(0, os.SEEK_END) > limit:
            raise InvocationError(role, "diagnostic limit exceeded", _tail(output, limit))
        output.seek(0)
        return output.read()
