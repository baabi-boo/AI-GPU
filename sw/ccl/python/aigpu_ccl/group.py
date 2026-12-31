# SPDX-License-Identifier: Apache-2.0
"""Synchronous process collectives with dynamic rank-local shape negotiation."""

from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import threading

from . import _abi, _shapes
from . import _transport as abi
from ._util import instance, integer
from .plan import Plan
from .request import Options, Request
from .session import Program, Session
from .topology import Topology
from .transport import Call, Outcome, Report


@dataclass(frozen=True, slots=True)
class CacheStats:
    """Manifest bytes exclude the compiled graph and Python object overhead."""
    entries: int
    manifest_bytes: int
    hits: int
    misses: int
    evictions: int
    bypasses: int


@dataclass(frozen=True, slots=True)
class GroupResult:
    """The shape round and tensor round have distinct sequence numbers."""
    request: Request
    metadata: Report
    result: Outcome

    @property
    def output(self):
        return self.result.output

    @property
    def traffic_bytes(self):
        """All local bytes sent and received on the private stream sockets."""
        meta = self.metadata.traffic
        data = self.result.report.traffic
        return meta.sent_bytes + meta.received_bytes + data.sent_bytes + data.received_bytes


def _topology(session, topology):
    if topology is None:
        return Topology.uniform(session.size, library=session._api.path)
    api = instance(topology, Topology, "topology")._api
    abi.compatible(session._api, api)
    if topology.info.ranks != session.size:
        raise ValueError("group topology must contain exactly the session members")
    with topology._lease() as graph:
        api.check(api.Retain(graph))
        return Topology._adopt(api, graph)


class Group:
    """Infer a complete tensor plan from one input per rank.

    The group borrows the session and owns its topology reference and
    manifest cache. Each operation consumes a shape round followed by a
    tensor round with the same tag. Timeout applies separately to each.
    After a member enters, even a local Python error aborts the session
    so other workers do not wait for a missing tensor operation.
    """

    def __init__(self, session, *, topology=None, options=Options(), cache_entries=16,
                 manifest_bytes=64 << 20):
        self._session = instance(session, Session, "session")
        self._bound = integer(cache_entries, "cache_entries")
        self._limit = integer(manifest_bytes, "manifest_bytes")
        self._options = instance(options, Options, "options")
        self._cache = OrderedDict()
        self._bytes = self._hits = self._misses = self._evictions = self._bypasses = 0
        self._lock = threading.Lock()
        self._running = False
        self._closed = False
        with self._session._lease():
            self._topology = _topology(self._session, topology)

    @property
    def session(self):
        return self._session

    @property
    def rank(self):
        return self.session.rank

    @property
    def size(self):
        return self.session.size

    @property
    def options(self):
        return self._options

    @property
    def cache(self):
        with self._lock:
            return CacheStats(len(self._cache), self._bytes, self._hits,
                              self._misses, self._evictions, self._bypasses)

    @property
    def closed(self):
        with self._lock:
            return self._closed

    def _evict(self):
        _, previous = self._cache.popitem(last=False)
        self._bytes -= previous.info.agreement_bytes
        self._evictions += 1
        previous.close()

    def _clear(self):
        if self._running:
            raise _abi.CollectiveError(_abi.Status.INVALID_ORDER, "group is running")
        while self._cache:
            self._evict()

    def trim(self):
        """Release every cached program between calls."""
        with self._lock:
            self._clear()

    def close(self):
        """Release owned native objects. The session remains caller-owned."""
        with self._lock:
            if not self._closed:
                self._clear()
                self._topology.close()
                self._closed = True

    def _check(self):
        if self._closed:
            raise _abi.CollectiveError(_abi.Status.INVALID_HANDLE, "group closed")

    def __enter__(self):
        with self._lock:
            self._check()
        return self

    def __exit__(self, *args):
        self.close()

    def _program(self, request):
        with self._lock:
            found = self._cache.get(request)
            if found is not None:
                self._cache.move_to_end(request)
                self._hits += 1
                return nullcontext(found)
            self._misses += 1
        with Plan.compile(self._topology, request, self._options) as plan:
            program = Program.prepare(plan, max_bytes=self.session.limits.agreement_bytes)
        try:
            if program.info.largest_packet > self.session.limits.packet_bytes:
                raise ValueError("collective plan exceeds the packet limit")
            size = program.info.agreement_bytes
            with self._lock:
                if not self._bound or size > self._limit:
                    self._bypasses += 1
                    return program
                while len(self._cache) >= self._bound or size > self._limit - self._bytes:
                    self._evict()
                self._cache[request] = program
                self._bytes += size
                return nullcontext(program)
        except BaseException:
            program.close()
            raise

    @contextmanager
    def _transaction(self):
        """Reserve the entire sequence of shape, data and validation rounds."""
        with self.session._active() as comm:
            with self._lock:
                self._check()
                self._running = True
            try:
                yield comm
            except BaseException:
                # The lease stays valid even if another thread released
                # the last Python-visible session reference.
                self.session._api.Abort(comm)
                raise
            finally:
                with self._lock:
                    self._running = False

    def _exchange(self, comm, operation, source, output, call, *, context=b"", **fields):
        item = _shapes.describe(operation, self.rank, self.size, source, **fields)
        metadata = self.session._gather(comm, context + item.encode(), call)
        if any(not data.startswith(context) for data in metadata.records):
            raise ValueError("ranks disagree on collective execution context")
        records = tuple(data[len(context):] for data in metadata.records)
        request = _shapes.infer(item, records)
        with self._program(request) as program:
            result = program._execute(comm, self.rank, source, output, call)
        return GroupResult(request, metadata.report, result)

    def _run(self, operation, source, output, call, **fields):
        with self._transaction() as comm:
            return self._exchange(comm, operation, source, output, call, **fields)

    def all_reduce(self, source, reduction="sum", *, overflow="saturate", output=None, call=Call()):
        """Reduce equal-shaped inputs and replicate the reduced tensor."""
        return self._run("all_reduce", source, output, call, reduction=reduction, overflow=overflow)

    def reduce(self, source, root=0, reduction="sum", *, overflow="saturate", output=None,
               call=Call()):
        """Reduce equal-shaped inputs. Only root receives an output."""
        return self._run("reduce", source, output, call, root=root, reduction=reduction,
                         overflow=overflow)

    def broadcast(self, source, root=0, *, output=None, call=Call()):
        """Replicate one tensor. Non-root ranks supply None."""
        return self._run("broadcast", source, output, call, root=root)

    def reduce_scatter(self, source, lengths=None, axis=-1, reduction="sum", *,
                       overflow="saturate", output=None, call=Call()):
        """Reduce equal-shaped tensors then select the local partition."""
        return self._run("reduce_scatter", source, output, call, axis=axis, lengths=lengths,
                         reduction=reduction, overflow=overflow)

    def all_gather(self, source, axis=-1, *, output=None, call=Call()):
        """Replicate rank-major concatenation along a possibly uneven axis."""
        return self._run("all_gather", source, output, call, axis=axis)

    def all_to_all_v(self, source, counts, axis=0, *, output=None, call=Call()):
        """Supply destination-ordered blocks. Output blocks are source-ordered."""
        return self._run("all_to_all", source, output, call, axis=axis, lengths=counts)

    def scatter(self, source, lengths=None, axis=-1, root=0, *, output=None, call=Call()):
        """Split a single root tensor. Non-root ranks supply None."""
        return self._run("scatter", source, output, call, root=root, axis=axis, lengths=lengths)

    def gather(self, source, root=0, axis=-1, *, output=None, call=Call()):
        """Concatenate rank inputs along an uneven axis at root only."""
        return self._run("gather", source, output, call, root=root, axis=axis)

    def send_receive(self, source, sender, destination, *, output=None, call=Call()):
        """Transfer one tensor. All members participate, only sender supplies data."""
        return self._run("send_receive", source, output, call, root=sender, destination=destination)
