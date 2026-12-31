# SPDX-License-Identifier: Apache-2.0
"""Explicit host scheduler, staging buffers and DRM commands for asynchronous replay."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass

from . import _abi as a
from ._base import DriverError, Owned, Status, bounded, checked, flag, number, optional, payload, timeout
from .config import Advice, Domain, Pressure, Priority
from .device import Lease
from .program import Budget, Program
from .region import Region


@dataclass(frozen=True)
class Completion:
    status: Status
    cause: Status
    origin: int

    @property
    def done(self):
        return self.status not in (Status.PENDING, Status.TIMEOUT, Status.WOULD_DEADLOCK)

    @property
    def succeeded(self):
        return self.status is Status.SUCCESS


class ExecutionError(DriverError):
    """Asynchronous operation failed. completion.cause and origin identify its root."""

    def __init__(self, error, result):
        self.completion = result
        super().__init__(error.operation, error.status, error.detail, error.progress)


def _completion(owner, operation, *args, raise_on_error):
    """Keep asynchronous completions distinct from API errors and validation failures."""
    value = a.Completion()
    try:
        owner._call(operation, *args, ct.byref(value))
    except DriverError as error:
        if error.status != value.status:
            raise
        result = Completion(Status(value.status), Status(value.cause), value.origin)
        if raise_on_error:
            raise ExecutionError(error, result) from None
        return result
    return Completion(Status(value.status), Status(value.cause), value.origin)


def _after(owner, second, waits, entry, result, dependency):
    refs = bounded(waits, 4096 if dependency is Node else 65536)
    for ref in refs:
        checked(ref, dependency)
    with owner._pin(second, *refs) as handles:
        entries = (a.Handle * len(refs))(*handles[2:])
        return owner._api.create(result, entry, handles[0], handles[1], len(entries), entries)


def _text(value):
    if not value or value[-1]:
        raise RuntimeError("missing terminator in host text result")
    return value[:-1].decode("utf8", "replace")


class Context(Owned):
    """A host execution context. Keep it open while submitting new work."""

    @property
    def id(self):
        return self._query(a.U64, "ContextId").value

    def allocate(self, size):
        return self._create(Buffer, "BufferAllocate", number(size, "size", minimum=1))

    def stream(self, priority=Priority.NORMAL):
        return self._create(Stream, "StreamCreate", checked(priority, Priority))

    def queue_stats(self):
        return self._query(a.QueueStats, "ContextQueueStats")

    def pool_stats(self):
        return self._query(a.PoolStats, "ContextPoolStats")

    def trim(self, keep_bytes=0):
        """Return the bytes reclaimed from idle host slabs."""
        return self._query(a.Size, "ContextTrim", number(keep_bytes, "keep_bytes")).value

    def synchronize(self, timeout_ns=None):
        """Wait for a snapshot of outstanding jobs, raising on error or timeout."""
        return _completion(self, "ContextSynchronize", timeout(timeout_ns), raise_on_error=True)

    def shutdown(self):
        """Stop admission and drain scheduled work across all references."""
        self._call("ContextClose")


class Buffer(Owned):
    """Scheduler-owned host storage. Commands below capture this view for replay."""

    @property
    def info(self):
        return self._query(a.BufferInfo, "BufferGetInfo")

    def slice(self, offset, size=None):
        start = number(offset, "offset")
        if size is None:
            size = self.info.bytes - start
        return self._create(Buffer, "BufferSlice", start, number(size, "size", minimum=1))

    def _relation(self, other, name):
        with self._pin(checked(other, Buffer)) as handles:
            return bool(self._api.query(a.U32, name, *handles).value)

    def contains(self, other):
        return self._relation(other, "BufferContains")

    def overlaps(self, other):
        return self._relation(other, "BufferOverlaps")

    def upload(self, source):
        """Create a command capturing an owned snapshot of the source bytes."""
        data = payload(source, maximum=self.info.bytes)
        return self._create(Command, "CommandUpload", data, len(data))

    def fill(self, pattern):
        data = payload(pattern, maximum=128)
        return self._create(Command, "CommandFill", data, len(data))

    def copy_from(self, source):
        with self._pin(checked(source, Buffer)) as handles:
            return self._api.create(Command, "CommandCopy", *handles)


class Stream(Owned):
    """FIFO host stream with sticky failures until explicitly reset."""

    @property
    def info(self):
        return self._query(a.StreamInfo, "StreamGetInfo")

    def submit(self, command, *, after=()):
        return _after(self, checked(command, Command), after, "StreamSubmit", Ticket, Ticket)

    def query(self):
        return _completion(self, "StreamQuery", raise_on_error=False)

    def wait(self, before):
        """Enqueue a dependency without waiting on this host thread."""
        with self._pin(checked(before, Ticket)) as handles:
            return self._api.create(Ticket, "StreamWait", *handles)

    def synchronize(self, timeout_ns=None):
        return _completion(self, "StreamSynchronize", timeout(timeout_ns), raise_on_error=True)

    def reset(self):
        """Clear a terminal failure after diagnosing its cause."""
        self._call("StreamReset")

    def upload(self, destination, source):
        data = payload(source, maximum=checked(destination, Buffer).info.bytes)
        with self._pin(destination) as handles:
            return self._api.create(Ticket, "StreamUpload", *handles, data, len(data))

    def download(self, source):
        with self._pin(checked(source, Buffer)) as handles:
            return self._api.create(Readback, "StreamDownload", *handles)

    def retire(self, allocation):
        """Retire the entire host allocation, including all existing views."""
        with self._pin(checked(allocation, Buffer)) as handles:
            return self._api.create(Ticket, "StreamRetire", *handles)

    def bridge(self, lease):
        with self._pin(checked(lease, Lease)) as handles:
            return self._api.create(Bridge, "DrmBridgeCreate", *handles)


class Ticket(Owned):
    """A particular submission. Query returns failures, wait raises ExecutionError."""

    @property
    def id(self):
        return self._query(a.U64, "TicketId").value

    def query(self):
        return _completion(self, "TicketQuery", raise_on_error=False)

    def wait(self, timeout_ns=None):
        return _completion(self, "TicketWait", timeout(timeout_ns), raise_on_error=True)

    def cancel(self):
        """Request cancellation. Returns false if already running or complete."""
        return bool(self._query(a.U32, "TicketCancel").value)

    def profile(self):
        return self._query(a.Profile, "TicketProfile")

    def message(self):
        """Return the recorded worker diagnostic for a terminal ticket."""
        if not self.query().done:
            raise RuntimeError("ticket diagnostic is pending")
        return _text(self._read_bytes("TicketMessage"))


class StreamEvent(Owned):
    """Rerecordable event. Each generation returns its own owned ticket."""

    def record(self, stream):
        generation = a.U64()
        with self._pin(checked(stream, Stream)) as handles:
            ticket = self._api.create(Ticket, "EventRecord", *handles, ct.byref(generation))
            return generation.value, ticket

    def snapshot(self):
        generation = a.U64()
        ticket = self._create(Ticket, "EventSnapshot", ct.byref(generation))
        return generation.value, ticket

    def wait(self, stream):
        with self._pin(checked(stream, Stream)) as handles:
            return self._api.create(Ticket, "EventWait", *handles)


class Readback(Owned):
    """The result stays available independently of the source host allocation."""

    def ticket(self):
        return self._create(Ticket, "ReadbackTicket")

    def copy(self):
        """Wait for completion and return an independent bytes object."""
        return self._read_bytes("ReadbackCopy")


class Command(Owned):
    """Replayable, independently owned host command."""

    @property
    def label(self):
        return _text(self._read_bytes("CommandLabel"))

    @property
    def kind(self):
        return _text(self._read_bytes("CommandKind"))


class Bridge(Owned):
    """Make host commands for one lease and scheduler. Guards compare on dispatch."""

    def execute(self, program, budget=None):
        with self._pin(checked(program, Program)) as handles:
            return self._api.create(Command, "DrmCommandExecute", *handles, optional(budget, Budget))

    def upload(self, destination, source, *, expected=0):
        """Copy a scheduler buffer into a driver region."""
        with self._pin(checked(destination, Region), checked(source, Buffer)) as handles:
            return self._api.create(Command, "DrmCommandUpload", *handles, number(expected, "expected"))

    def download(self, destination, source, *, expected=0):
        """Copy a driver region into a scheduler buffer."""
        with self._pin(checked(destination, Buffer), checked(source, Region)) as handles:
            return self._api.create(Command, "DrmCommandDownload", *handles, number(expected, "expected"))

    def fill(self, destination, pattern, *, expected=0, paged=False):
        data = payload(pattern, maximum=16)
        with self._pin(checked(destination, Region)) as handles:
            return self._api.create(Command, "DrmCommandFill", *handles, data, len(data),
                                    number(expected, "expected"), flag(paged, "paged"))

    def prefetch(self, region, domain):
        with self._pin(checked(region, Region)) as handles:
            return self._api.create(Command, "DrmCommandPrefetch", *handles, checked(domain, Domain))

    def discard(self, region, *, expected=0):
        with self._pin(checked(region, Region)) as handles:
            return self._api.create(Command, "DrmCommandDiscard", *handles, number(expected, "expected"))

    def advise(self, region, advice, *, expected=0):
        with self._pin(checked(region, Region)) as handles:
            return self._api.create(Command, "DrmCommandAdvise", *handles, checked(advice, Advice)._record(),
                                    number(expected, "expected"))

    def evict(self, region, *, expected=0):
        with self._pin(checked(region, Region)) as handles:
            return self._api.create(Command, "DrmCommandEvict", *handles, number(expected, "expected"))

    def trim(self, pressure=Pressure()):
        return self._create(Command, "DrmCommandTrim", checked(pressure, Pressure)._record())


class Node(Owned):
    @property
    def index(self):
        return self._query(a.Size, "NodeIndex").value


class Graph(Owned):
    """Mutable plan. Instantiate checks hazards, cycles and resource bounds."""

    def __len__(self):
        return self._query(a.Size, "GraphSize").value

    def add(self, command, *, after=()):
        return _after(self, checked(command, Command), after, "GraphAdd", Node, Node)

    def command(self, node):
        with self._pin(checked(node, Node)) as handles:
            return self._api.create(Command, "GraphGetCommand", *handles)

    def connect(self, before, after):
        with self._pin(checked(before, Node), checked(after, Node)) as handles:
            self._api.call("GraphConnect", *handles)

    def disconnect(self, before, after):
        with self._pin(checked(before, Node), checked(after, Node)) as handles:
            self._api.call("GraphDisconnect", *handles)

    def instantiate(self, *, infer_hazards=False, reduce_transitive=True):
        options = a.GraphOptions(ct.sizeof(a.GraphOptions), flag(infer_hazards, "infer_hazards"),
                                 flag(reduce_transitive, "reduce_transitive"))
        return self._create(Executable, "GraphInstantiate", options)


@dataclass(frozen=True)
class Plan:
    """DOT and statistics from one executable generation."""

    stats: a.GraphStats
    dot: str


class Executable(Owned):
    """Patchable replay plan. Existing runs keep their original generation."""

    @property
    def generation(self):
        return self._query(a.U64, "GraphExecGeneration").value

    def fork(self):
        return self._create(Executable, "GraphExecFork")

    def plan(self):
        with self._create(Owned, "GraphExecPlan") as plan:
            stats = plan._query(a.GraphStats, "GraphPlanStats")
            return Plan(stats, _text(plan._read_bytes("GraphPlanDot")))

    def update(self, expected, patches):
        """Replace node commands in one checked generation change."""
        changes = bounded(patches, 4096)
        operands = []
        for node, command in changes:
            operands.extend((checked(node, Node), checked(command, Command)))
        with self._pin(*operands) as handles:
            table = (a.Patch * len(changes))()
            for index, cell in enumerate(table):
                cell.node = handles[1 + 2 * index]
                cell.command = handles[2 + 2 * index]
            result = self._api.query(a.U64, "GraphExecUpdate", handles[0], number(expected, "expected"),
                                     len(table), table)
            return result.value

    def launch(self, stream, *, after=()):
        return _after(self, checked(stream, Stream), after, "GraphLaunch", Run, Ticket)


class Run(Owned):
    """Tickets for one launch of a particular graph generation."""

    @property
    def generation(self):
        return self._query(a.U64, "GraphRunGeneration").value

    def ticket(self, node):
        with self._pin(checked(node, Node)) as handles:
            return self._api.create(Ticket, "GraphRunTicket", *handles)

    def completion(self):
        return self._create(Ticket, "GraphRunCompletion")

    def wait(self, timeout_ns=None):
        with self.completion() as ticket:
            return ticket.wait(timeout_ns)

    def cancel(self):
        """Request cancellation of pending nodes. Return the accepted count."""
        return self._query(a.Size, "GraphRunCancel").value
