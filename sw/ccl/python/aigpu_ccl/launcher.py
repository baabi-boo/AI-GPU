# SPDX-License-Identifier: Apache-2.0
"""Launch and reap trusted local collective workers without a shell."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from enum import IntEnum
import os
import sys

from . import _abi
from . import _transport as abi
from ._util import instance, integer, sequence
from .session import _buffers, _epoch


class Stop(IntEnum):
    COMPLETE = 0
    WORKER_FAILURE = 1
    TIMEOUT = 2
    CANCELLED = 3


@dataclass(frozen=True, slots=True)
class Exit:
    rank: int
    pid: int
    code: int
    signal_number: int

    @property
    def success(self):
        return not (self.code or self.signal_number)


@dataclass(frozen=True, slots=True)
class JobReport:
    reason: Stop
    workers: tuple[Exit, ...]
    elapsed_ns: int

    @property
    def success(self):
        return (self.reason == Stop.COMPLETE and bool(self.workers)
                and all(item.success for item in self.workers))

    def check(self):
        if not self.success:
            raise WorkerFailure(self)
        return self


class WorkerFailure(RuntimeError):
    """A job completed with a failure, cancellation or timeout."""

    def __init__(self, report):
        self.report = report
        failed = []
        for entry in report.workers:
            if not entry.success:
                status = (f"signal {entry.signal_number}" if entry.signal_number
                          else f"exit {entry.code}")
                failed.append(f"rank {entry.rank} {status}")
        detail = ", ".join(failed)
        super().__init__(f"collective job {report.reason.name.lower()} ({detail})")


def _text(value, name):
    text = instance(os.fspath(value), str, name)
    if "\0" in text:
        raise ValueError(f"embedded NUL in {name}")
    return text


@dataclass(frozen=True, slots=True)
class Worker:
    """A single direct child and its literal argument vector.

    The executable uses an absolute path. Arguments exclude argv[0] and
    the session startup record. The child inherits this process's
    environment and standard streams. Set directory for a private cwd.
    """
    executable: str
    arguments: tuple[str, ...] = ()
    directory: str | None = None

    def __post_init__(self):
        executable = _text(self.executable, "executable")
        if not os.path.isabs(executable):
            raise ValueError("worker executable must be an absolute path")
        object.__setattr__(self, "executable", executable)
        arguments = sequence(self.arguments, "arguments", abi.MAX_ARGS)
        values = tuple(_text(argument, "argument") for argument in arguments)
        object.__setattr__(self, "arguments", values)
        total = len(os.fsencode(executable)) + 1
        total += sum(len(os.fsencode(value)) + 1 for value in values)
        if self.directory is not None:
            directory = _text(self.directory, "working directory")
            if not directory:
                raise ValueError("empty working directory")
            object.__setattr__(self, "directory", directory)
            total += len(os.fsencode(directory)) + 1
        if total > abi.MAX_WORKER_BYTES:
            raise ValueError("worker arguments exceed the byte budget")

    @classmethod
    def python(cls, script, arguments=(), *, directory=None):
        """Run a Python script in the current interpreter and environment."""
        path = os.path.abspath(_text(script, "script"))
        rest = sequence(arguments, "arguments", abi.MAX_ARGS - 2)
        return cls(sys.executable, ("-B", path, *rest), directory)

    @classmethod
    def module(cls, module, arguments=(), *, directory=None):
        """Run an importable Python module with the current interpreter."""
        name = instance(module, str, "module")
        if not all(part.isidentifier() for part in name.split(".")):
            raise ValueError("worker module must be a dotted identifier")
        rest = sequence(arguments, "arguments", abi.MAX_ARGS - 3)
        return cls(sys.executable, ("-B", "-m", name, *rest), directory)

    def _native(self):
        count = len(self.arguments)
        arguments = (ct.c_char_p * count)(*(os.fsencode(x) for x in self.arguments))
        directory = None if self.directory is None else os.fsencode(self.directory)
        return abi.Worker(os.fsencode(self.executable), arguments, count, directory)


class Job(_abi.Owned):
    """A process group with exclusive direct-child reaping.

    Do not install another child reaper. Closing a live job kills and
    reaps its remaining direct children after any active wait returns.
    Use cancel() to interrupt an ongoing wait from another thread.
    """

    __slots__ = ("_size", "_epoch")

    @classmethod
    def launch(cls, workers, epoch, *, socket_bytes=0, library=None):
        members = sequence(workers, "workers", minimum=1)
        entries = (abi.Worker * len(members))()
        for rank, worker in enumerate(members):
            entries[rank] = instance(worker, Worker, "worker")._native()
        api = abi.library(library)
        generation = _epoch(epoch)
        job = cls._create(api, api.Launch, generation, entries, len(entries), _buffers(socket_bytes))
        job._size = len(members)
        job._epoch = generation
        return job

    @property
    def size(self):
        return self._size

    @property
    def epoch(self):
        return self._epoch

    def cancel(self):
        """Wake a waiter or mark the next wait for cancellation."""
        with self._lease() as job:
            self._api.check(self._api.CancelJob(job))

    def wait(self, timeout_ms=30000, *, grace_ms=250):
        """Return a repeatable final report. Only one waiter may be active."""
        timeout = integer(timeout_ms, "timeout_ms", abi.MAX_TIMEOUT)
        grace = integer(grace_ms, "grace_ms", abi.MAX_TIMEOUT)
        record = self._get(abi.JobReport, self._api.WaitJob, timeout, grace)
        results = tuple(Exit(item.rank, item.pid, item.code, item.signal_number)
                        for item in record.workers[:record.size])
        return JobReport(Stop(record.reason), results, record.elapsed_ns)
