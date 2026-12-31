# SPDX-License-Identifier: Apache-2.0
"""Repeated ordered graph launches with owned host inputs, outputs and profiles."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
import itertools
import threading

from .._base import DriverError, Status, bounded, checked, flag
from ..config import Priority
from ..device import Lease, Runtime
from ..host import Command, Context, Ticket
from ..program import Budget
from . import ports
from .copy import CopyPlan
from .ports import PipelineLimits


@dataclass(frozen=True, slots=True)
class Step:
    """A snapshot of one graph worker job. Times use the host scheduler clock."""

    name: str
    kind: str
    job: int
    worker: int
    status: Status
    queued_ns: int
    start_ns: int
    finish_ns: int
    read_bytes: int
    written_bytes: int

    @classmethod
    def _load(cls, name, record):
        return cls(name, record.kind.decode("utf-8", "replace"), record.job, record.worker,
                   Status(record.completion.status), record.queued_ns, record.start_ns, record.finish_ns,
                   record.bytes_read, record.bytes_written)


class _OwnedGroup:
    """Own a bounded table of independent native references."""

    def _adopt(self, refs, owner):
        self._refs = tuple(refs)
        self._owner = owner

    @property
    def closed(self):
        return self._owner.closed

    def __enter__(self):
        self._owner.__enter__()
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        for ref in self._refs:
            ref.close()

    def __copy__(self):
        return self.retain()


class Invocation(_OwnedGroup):
    """One launch. Readbacks and profiling data outlive the submitting pipeline."""

    @classmethod
    def _collect(cls, graph, nodes, outputs, readback):
        result = object.__new__(cls)
        with ExitStack() as refs:
            jobs = [refs.enter_context(graph.retain())]
            result._run = jobs[0]
            result._nodes = []
            result._outputs = outputs
            result._readback = None
            if readback is not None:
                result._readback = refs.enter_context(readback.retain())
                jobs.append(result._readback)
            for label, node in nodes:
                handle = refs.enter_context(node.retain())
                result._nodes.append((label, handle))
                jobs.append(handle)
            result._adopt(jobs, result._run)
            refs.pop_all()
        return result

    def retain(self):
        return type(self)._collect(self._run, self._nodes, self._outputs, self._readback)

    def completion(self):
        """The terminal graph or readback ticket, suitable for stream dependencies."""
        return self._readback.ticket() if self._readback is not None else self._run.completion()

    def wait(self, timeout_ns=None):
        with self.completion() as ticket:
            return ticket.wait(timeout_ns)

    def cancel(self):
        """Cancel pending graph nodes. A dispatched command can still complete."""
        return self._run.cancel()

    def profile(self):
        """Graph nodes only. Host injection and the final readback are outside this list."""
        with self.retain() as run:
            records = []
            for label, node in run._nodes:
                with run._run.ticket(node) as ticket:
                    records.append(Step._load(label, ticket.profile()))
            return tuple(records)

    def arrays(self, *, bits=False, timeout_ns=None):
        """Wait and return all output arrays, independently of any later submission."""
        flag(bits, "bits")
        with self.retain() as result:
            result.wait(timeout_ns)
            if result._readback is None:
                return {}
            return result._outputs.unpack(result._readback.copy(), bits=bits)


class ReadbackError(DriverError):
    """The graph was admitted, but the final readback could not be submitted.

    The invocation may still write device state. Use completion() or
    profile() on graph to observe that work. No output arrays are available.
    """

    def __init__(self, cause, graph):
        self.graph = graph
        super().__init__(cause.operation, cause.status, cause.detail, cause.progress)


class Pipeline(_OwnedGroup):
    """One reusable host graph with a private stream and two packed staging buffers.

    Input and output mappings bind names to Tensor objects. The body is a
    sequence of CopyPlan instances or native host commands. Nodes are
    ordered as all input pushes, the body, then all output pulls. Shared
    owners serialize admission on this stream, including the final readback.
    """

    def __init__(self, runtime, host, lease, steps=(), *, inputs=None, outputs=None, budget=None,
                 priority=Priority.NORMAL, limits=PipelineLimits()):
        checked(runtime, Runtime)
        checked(host, Context)
        checked(lease, Lease)
        checked(limits, PipelineLimits)
        self._lock = threading.Lock()
        body = bounded(steps, limits.nodes)
        if budget is not None:
            checked(budget, Budget)._record()
            if not any(isinstance(step, CopyPlan) for step in body):
                raise ValueError("execution budget requires at least one copy plan")
        middle = 0
        for step in body:
            if isinstance(step, CopyPlan):
                middle += step.cost.programs
            else:
                checked(step, Command)
                middle += 1
        with ExitStack() as temp, ExitStack() as refs:
            owner = temp.enter_context(lease.retain())
            scheduler = temp.enter_context(host.retain())
            self._inputs, pushes = ports.bind(temp, inputs, owner, True, limits)
            self._outputs, pulls = ports.bind(temp, outputs, owner, False, limits)
            nodes = sum(entry.nodes for port in (self._inputs, self._outputs) for entry in port.entries)
            if middle + nodes > limits.nodes:
                raise ValueError("pipeline exceeds graph node limit")
            if self._inputs.bytes + self._outputs.bytes > limits.staging:
                raise ValueError("pipeline exceeds staging byte limit")
            stream = refs.enter_context(scheduler.stream(priority))
            self._stream = stream
            keep = [stream]

            def stage(size):
                if not size:
                    return None
                buffer = refs.enter_context(scheduler.allocate(size))
                keep.append(buffer)
                return buffer

            self._input = stage(self._inputs.bytes)
            self._output = stage(self._outputs.bytes)
            graph = temp.enter_context(runtime.graph())
            bridge = temp.enter_context(stream.bridge(owner))
            sequence = itertools.chain(
                ports.connections(self._inputs, pushes, bridge, self._input, True),
                ports.body(body, bridge, budget),
                ports.connections(self._outputs, pulls, bridge, self._output, False),
            )
            self._nodes = ports.commands(graph, sequence)
            for _, node in self._nodes:
                keep.append(refs.enter_context(node))
            self._program = refs.enter_context(graph.instantiate())
            keep.append(self._program)
            self._adopt(keep, self._stream)
            refs.pop_all()

    def retain(self):
        result = object.__new__(type(self))
        result._lock = self._lock
        result._inputs = self._inputs
        result._outputs = self._outputs
        with ExitStack() as refs:
            owners = {obj: refs.enter_context(obj.retain()) for obj in self._refs}
            result._stream = owners[self._stream]
            result._program = owners[self._program]
            result._input = owners.get(self._input)
            result._output = owners.get(self._output)
            result._nodes = tuple((key, owners[node]) for key, node in self._nodes)
            result._adopt(owners.values(), result._stream)
            refs.pop_all()
        return result

    @property
    def inputs(self):
        return self._inputs

    @property
    def outputs(self):
        return self._outputs

    def plan(self):
        return self._program.plan()

    def submit(self, arrays=None, *, bits=False, after=()):
        """Capture all input bytes, then enqueue a graph and optional readback.

        Admission may fail after a private input upload. Only an admitted
        graph touches device state. ReadbackError exposes such a graph if
        the output transfer itself cannot be enqueued. Execution errors
        remain sticky on the private stream until reset.
        """
        packed = self._inputs.pack(arrays, bits=bits)
        dependencies = tuple(checked(t, Ticket) for t in bounded(after, 65536))
        with self.retain() as owner, self._lock, ExitStack() as refs:
            stream = owner._stream
            if owner._input is not None:
                refs.enter_context(stream.upload(owner._input, packed))
            graph = refs.enter_context(owner._program.launch(stream, after=dependencies))
            readback = None
            if owner._output is not None:
                try:
                    readback = refs.enter_context(stream.download(owner._output))
                except DriverError as error:
                    run = Invocation._collect(graph, owner._nodes, ports.Ports((), 0), None)
                    raise ReadbackError(error, run) from error
            return Invocation._collect(graph, owner._nodes, owner._outputs, readback)

    def synchronize(self, timeout_ns=None):
        """Drain the private stream prefix admitted before this call."""
        with self._stream.retain() as stream, self._lock:
            return stream.synchronize(timeout_ns)

    def reset(self):
        """Reset a terminal stream failure after inspecting and correcting its cause."""
        with self._stream.retain() as stream, self._lock:
            stream.reset()
