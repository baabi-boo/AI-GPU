# SPDX-License-Identifier: Apache-2.0
"""PyTorch process groups backed by the local B2 CCL transport."""

from __future__ import annotations

from contextlib import contextmanager, ExitStack
from dataclasses import replace
from datetime import timedelta
from functools import wraps
import threading

import torch
import torch.distributed as dist
import aigpu_ccl as ccl

from .agreement import Command, Lane
from .peers import Peers
from .progress import Progress
from .rendezvous import connect
from .settings import Settings, check, number
from .tensors import reduction, sequence, shards, single, stacked


def _guard(fn):
    """On a local preflight error wake any ranks already waiting for this operation."""
    @wraps(fn)
    def method(self, *args, **kwargs):
        self._progress.check_caller()
        self._peers.check_caller()
        try:
            return fn(self, *args, **kwargs)
        except BaseException:
            self.abort()
            raise
    return method


def _root(opts, size):
    check(getattr(opts, "rootTensor", 0) == 0, "only one tensor per rank is supported")
    value = getattr(opts, "rootRank", 0 if opts is None else opts)
    return number(value, "root", 0, size - 1)


def _columns(outputs, inputs, count, kind):
    inputs = sequence(inputs, kind + " inputs")
    outputs = sequence(outputs, kind + " outputs", len(inputs))
    for outer, inner in zip(outputs, inputs, strict=True):
        if kind == "allgather":
            yield Lane.make((inner,), stacked(outer, inner, count))
        else:
            yield Lane.make(stacked(inner, outer, count), (outer,))


class ProcessGroupAIGPU(dist.ProcessGroup):
    """An ordered local rank. Takes exclusive ownership of the supplied session."""

    def __init__(self, session, settings=Settings(), *, store=None):
        check(isinstance(session, ccl.Session) and not session.closed, "expected an open CCL session")
        check(isinstance(settings, Settings), "expected collective Settings")
        super().__init__(session.rank, session.size)
        self._name = f"local-{session.epoch}"
        self._description = ""
        self._progress = Progress(session, settings)
        try:
            self._peers = Peers(store, self._progress)
            self._progress.attach_peers(self._peers)
        except BaseException:
            self._progress.shutdown()
            raise

    # Native ProcessGroup forwards these calls to its C++ device
    # backends. A Python group has no such table. Keep the registered
    # identity here for subgroup lookup and unregistration.
    def _set_group_name(self, name):
        self._name = name

    @property
    def group_name(self):
        return self._name

    def _set_group_desc(self, description):
        self._description = description

    @property
    def group_desc(self):
        return self._description

    def getBackendName(self):
        return "aigpu"

    def _get_backend_name(self):
        return self.getBackendName()

    def _get_sequence_number_for_group(self):
        return self.stats()["submitted"]

    @property
    def _device_types(self):
        devices = [torch.device("cpu")]
        if torch._C._get_privateuse1_backend_name() == "aigpu":
            devices.append(torch.device("aigpu"))
        return devices

    def stats(self):
        return self._progress.stats()

    def history(self):
        return self._progress.history()

    def peer_stats(self):
        return self._peers.stats()

    def peer_history(self):
        return self._peers.history()

    def set_timeout(self, timeout):
        self._progress.set_timeout(timeout)
        self._peers.set_timeout(timeout)

    def _wait_for_pending_works(self):
        self._peers.check_caller()
        self._progress.drain()
        self._peers.drain()

    def abort(self):
        self._progress.abort()

    def shutdown(self):
        self._progress.shutdown()

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        if kind is not None:
            self.abort()
        self.shutdown()

    def _submit(self, op, lanes, opts, *, root=0, arithmetic=False, flavor=""):
        if op == "allreduce":
            check(getattr(opts, "sparseIndices", None) is None, "sparse all-reduce is unsupported")
        command = Command(op, tuple(lanes), root, reduction(opts) if arithmetic else "", flavor)
        timeout = opts if isinstance(opts, timedelta) else getattr(opts, "timeout", None)
        return self._progress.submit(command, timeout)

    @_guard
    def barrier(self, opts=None):
        return self._submit("barrier", (), opts)

    @_guard
    def broadcast(self, tensors, opts=None):
        root = _root(opts, self.size())
        value = single(tensors, "broadcast tensor")
        lane = Lane.make((value,) if self.rank() == root else (), (value,))
        return self._submit("broadcast", [lane], opts, root=root)

    @_guard
    def reduce(self, tensors, opts=None):
        root = _root(opts, self.size())
        value = single(tensors, "reduction tensor")
        lane = Lane.make((value,), (value,) if self.rank() == root else ())
        return self._submit("reduce", [lane], opts, root=root, arithmetic=True)

    @_guard
    def allreduce(self, tensors, opts=None):
        value = single(tensors, "all-reduce tensor")
        return self._submit("allreduce", [Lane.make((value,), (value,))], opts, arithmetic=True)

    @_guard
    def allreduce_coalesced(self, tensors, opts=None):
        items = sequence(tensors, "all-reduce tensors")
        return self._submit("allreduce", [Lane.make((t,), (t,)) for t in items],
                            opts, arithmetic=True, flavor="coalesced")

    @_guard
    def allgather(self, outputs, inputs, opts=None):
        value = single(inputs, "all-gather input")
        targets = outputs if isinstance(inputs, torch.Tensor) else single(outputs, "all-gather list")
        lane = Lane.make((value,), sequence(targets, "all-gather destinations", self.size()))
        return self._submit("allgather", [lane], opts)

    @_guard
    def _allgather_base(self, output, input, opts=None):
        lane = Lane.make((input,), stacked(output, input, self.size()))
        return self._submit("allgather", [lane], opts, flavor="tensor")

    @_guard
    def allgather_into_tensor_coalesced(self, outputs, inputs, opts=None):
        lanes = _columns(outputs, inputs, self.size(), "allgather")
        return self._submit("allgather", lanes, opts, flavor="tensor-list")

    @_guard
    def allgather_coalesced(self, outputs, inputs, opts=None):
        items = sequence(inputs, "all-gather inputs")
        rows = [sequence(row, "all-gather outputs", len(items))
                for row in sequence(outputs, "all-gather ranks", self.size())]
        lanes = [Lane.make((value,), col) for value, col in zip(items, zip(*rows), strict=True)]
        return self._submit("allgather", lanes, opts, flavor="coalesced")

    @_guard
    def gather(self, outputs, inputs, opts=None):
        root = _root(opts, self.size())
        value = single(inputs, "gather input")
        targets = ()
        if self.rank() == root:
            row = outputs if isinstance(inputs, torch.Tensor) else single(outputs, "gather output list")
            targets = sequence(row, "gather outputs", self.size())
        else:
            check(not outputs, "non-root gather does not accept outputs")
        return self._submit("gather", [Lane.make((value,), targets)], opts, root=root)

    @_guard
    def scatter(self, outputs, inputs, opts=None):
        root = _root(opts, self.size())
        output = single(outputs, "scatter output")
        sources = ()
        if self.rank() == root:
            row = inputs if isinstance(outputs, torch.Tensor) else single(inputs, "scatter input list")
            sources = sequence(row, "scatter inputs", self.size())
        else:
            check(not inputs, "non-root scatter does not accept inputs")
        return self._submit("scatter", [Lane.make(sources, (output,))], opts, root=root)

    @_guard
    def reduce_scatter(self, outputs, inputs, opts=None):
        output = single(outputs, "reduce-scatter output")
        row = inputs if isinstance(outputs, torch.Tensor) else single(inputs, "reduce-scatter row")
        sources = sequence(row, "reduce-scatter inputs", self.size())
        return self._submit("reduce_scatter", [Lane.make(sources, (output,))], opts, arithmetic=True)

    @_guard
    def _reduce_scatter_base(self, output, input, opts=None):
        lane = Lane.make(stacked(input, output, self.size()), (output,))
        return self._submit("reduce_scatter", [lane], opts, arithmetic=True, flavor="tensor")

    @_guard
    def reduce_scatter_tensor_coalesced(self, outputs, inputs, opts=None):
        lanes = _columns(outputs, inputs, self.size(), "reduce_scatter")
        return self._submit("reduce_scatter", lanes, opts, arithmetic=True, flavor="tensor-list")

    @_guard
    def alltoall(self, outputs, inputs, opts=None):
        sources = sequence(inputs, "all-to-all inputs", self.size())
        targets = sequence(outputs, "all-to-all outputs", self.size())
        return self._submit("alltoall", [Lane.make(sources, targets)], opts)

    @_guard
    def alltoall_base(self, output, input, output_split_sizes=(), input_split_sizes=(), opts=None):
        sources = shards(input, self.size(), input_split_sizes)
        targets = shards(output, self.size(), output_split_sizes)
        return self._submit("alltoall", [Lane.make(sources, targets)], opts, flavor="tensor")

    @_guard
    def send(self, tensors, dstRank, tag=0):
        return self._peers.submit(tensors, dstRank, tag, True)

    @_guard
    def recv(self, tensors, srcRank, tag=0):
        number(srcRank, "source rank", 0, self.size() - 1)
        return self._peers.submit(tensors, srcRank, tag, False)

    @_guard
    def recv_anysource(self, tensors, tag=0):
        return self._peers.submit(tensors, None, tag, False)


@contextmanager
def local(size, *, epoch=1, settings=Settings()):
    """Create ranks for threaded testing without global distributed initialization."""
    check(isinstance(settings, Settings), "expected collective Settings")
    with ExitStack() as stack:
        sessions = ccl.Session.local(size, epoch, limits=settings.limits, library=settings.library)
        for session in sessions:
            stack.callback(session.close)
        store = dist.HashStore()
        groups = tuple(stack.enter_context(ProcessGroupAIGPU(s, settings, store=store)) for s in sessions)
        yield groups


def _factory(options, settings):
    settings = Settings() if settings is None else settings
    check(isinstance(settings, Settings), "pg_options must be distributed.Settings")
    settings = replace(settings, timeout=options.timeout)
    session = connect(options.store, options.group_rank, options.group_size, settings)
    try:
        return ProcessGroupAIGPU(session, settings, store=options.store)
    except BaseException:
        session.close()
        raise


_registration = threading.Lock()


def register():
    """Register the backend for explicit `dist.init_process_group("aigpu")` calls."""
    check(dist.is_available(), "this PyTorch build lacks distributed support")
    with _registration:
        existing = dist.Backend._plugins.get("AIGPU")
        if existing is not None:
            check(existing.creator_fn is _factory, "a different aigpu backend is already registered")
            return
        dist.Backend.register_backend("aigpu", _factory, extended_api=True, devices=["cpu", "aigpu"])
