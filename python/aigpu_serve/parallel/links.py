# SPDX-License-Identifier: Apache-2.0
"""Bounded B2 CCL plan reuse and accounting for logical model-parallel ranks."""

from __future__ import annotations

from collections import Counter, OrderedDict, deque
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
import os
import threading
import time

import numpy as np

from ..errors import (Closed, Conflict, InvalidModel, InvalidRequest, NumericalError, ResourceLimit,
                      ServingError, array, boolean, check, integer, state)
from .mesh import Group, Mesh, bounded


class CollectiveFailure(ServingError):
    code = "collective_failure"


@dataclass(frozen=True, slots=True)
class Transport:
    plans: int = 64
    trace_events: int = 512
    rank_bytes: int = 1 << 28
    total_bytes: int = 1 << 30
    packet_bytes: int | None = None
    verify_plans: bool = False
    check_replicas: bool = False
    dies_per_device: int = 1
    local_delay_ns: int = 0
    remote_delay_ns: int = 0
    local_bytes_per_us: int = 1000
    remote_bytes_per_us: int = 1000

    def __post_init__(self):
        for field, minimum, maximum in (
            ("plans", 1, 4096), ("trace_events", 0, 1 << 18),
            ("rank_bytes", 1, 1 << 50), ("total_bytes", 1, 1 << 52),
            ("dies_per_device", 1, 128),
            ("local_delay_ns", 0, (1 << 32)-1), ("remote_delay_ns", 0, (1 << 32)-1),
            ("local_bytes_per_us", 1, (1 << 32)-1), ("remote_bytes_per_us", 1, (1 << 32)-1),
        ):
            object.__setattr__(self, field, integer(getattr(self, field), field, minimum, maximum))
        if self.packet_bytes is not None:
            value = integer(self.packet_bytes, "packet size", 1, 1 << 40)
            object.__setattr__(self, "packet_bytes", value)
        boolean(self.verify_plans, "verify plans")
        boolean(self.check_replicas, "check replicas")

    def create(self, api, size, library):
        dims = []
        remaining = size
        while remaining:
            width = min(self.dies_per_device, remaining)
            dims.append(width)
            remaining -= width
        local = api.Profile("d2d", self.local_delay_ns, self.local_bytes_per_us)
        remote = api.Profile("pcie", self.remote_delay_ns, self.remote_bytes_per_us)
        return api.Topology.grouped(dims, local, remote, library=library)


@dataclass(frozen=True, slots=True)
class Receipt:
    sequence: int
    operation: str
    axis: str
    group: tuple[int, ...]
    label: str
    algorithm: str
    transfers: int
    combined_elements: int
    payload_bytes: int
    workspace_bytes: int
    routed_bytes: int
    estimated_ns: int
    elapsed_ns: int
    cached: bool


class Counters:
    """Keep totals beyond the end of a bounded rolling collective trace."""

    def __init__(self, history):
        self._history = deque(maxlen=history)
        self._operations = Counter()
        self._payloads = Counter()
        self._algorithms = Counter()
        self._totals = Counter()
        self._peaks = Counter()

    def add(self, group, label, info, stats, elapsed_ns, cached):
        plan = info.estimate
        state(stats.saturated_elements == 0, "saturated native collective")
        state(len(group) == info.ranks, "collective rank accounting mismatch")
        state(stats.transfers == plan.transfers, "collective transfer count mismatch")
        state(stats.payload_bytes == plan.payload_bytes, "collective byte accounting mismatch")
        record = Receipt(self._totals["calls"], info.operation, group.axis, group.ranks, label,
                         info.algorithm, stats.transfers, stats.combined_elements, stats.payload_bytes,
                         plan.workspace_bytes, plan.routed_bytes, plan.estimated_ns, elapsed_ns, cached)
        self._history.append(record)
        self._operations[record.operation] += 1
        self._algorithms[record.algorithm] += 1
        self._payloads[record.axis] += record.payload_bytes
        self._totals["calls"] += 1
        self._totals["cache_hits"] += int(cached)
        for name in ("transfers", "combined_elements", "payload_bytes", "routed_bytes",
                     "estimated_ns", "elapsed_ns"):
            self._totals[name] += getattr(record, name)
        for name in ("workspace_bytes", "payload_bytes", "elapsed_ns"):
            self._peaks[name] = max(self._peaks[name], getattr(record, name))

    def snapshot(self, *, trace=False):
        result = {
            "totals": dict(self._totals),
            "peaks": dict(self._peaks),
            "operations": dict(self._operations),
            "algorithms": dict(self._algorithms),
            "payload_by_axis": dict(self._payloads),
            "lost_events": self._totals["calls"] - len(self._history),
        }
        if trace:
            result["trace"] = [asdict(receipt) for receipt in self._history]
        return result


def _binding():
    try:
        import aigpu_ccl
    except ImportError as exc:
        raise InvalidModel("include sw/ccl/python on PYTHONPATH for model parallelism") from exc
    return aigpu_ccl


def _size(value, label):
    check(isinstance(value, np.ndarray) and value.ndim == 2, f"expected a matrix for {label}")
    array(value, value.shape, label, exact_dtype=np.float32, finite=False)
    return value.nbytes


def _matrix(value, label):
    array(value, value.shape, label, exact_dtype=np.float32)
    return np.ascontiguousarray(value)


class Fabric:
    """One process and one scheduler thread own all subgroups and plans.

    Each operation calls the native B2 CCL library. No Python simulation
    of missing CCL operations is substituted.
    """

    def __init__(self, mesh, *, transport=Transport(), library=None):
        check(isinstance(mesh, Mesh), "expected a parallel mesh")
        check(isinstance(transport, Transport), "invalid transport settings")
        self.mesh = mesh
        self.transport = transport
        self._api = api = _binding()
        self._pid = os.getpid()
        self._owner = threading.current_thread()
        self._closed = False
        self._active = 0
        self._counters = Counters(transport.trace_events)
        self._topologies = {}
        self._plans = OrderedDict()
        self._evictions = 0
        self._failed = 0
        self._options = api.Options(rank_bytes=transport.rank_bytes, total_bytes=transport.total_bytes,
                                    packet_bytes=transport.packet_bytes)
        self._allowed = frozenset(item for axis in ("expert", "tensor", "pipeline", "world")
                                  for item in mesh.groups(axis))
        try:
            with self._call("create communicator"):
                self._world = transport.create(api, mesh.size, library)
        except (ImportError, OSError, AttributeError) as exc:
            raise InvalidModel("set AIGPU_CCL_LIBRARY to the built B2 CCL host library") from exc

    @property
    def closed(self):
        return self._closed

    def _ensure(self):
        check(not self._closed, "collective session closed", Closed)
        check(self._pid == os.getpid() and self._owner is threading.current_thread(),
              "collective session belongs to another worker", Conflict)

    def _validate(self, group):
        self._ensure()
        check(isinstance(group, Group) and group in self._allowed, "unknown collective group")

    @contextmanager
    def _call(self, operation):
        self._ensure()
        self._active += 1
        try:
            yield
        except self._api.CollectiveError as exc:
            self._failed += 1
            code = exc.status
            status = self._api.Status
            if code in (status.NO_MEMORY, status.RESOURCE_LIMIT):
                raise ResourceLimit(f"CCL {operation} exceeds configured limits") from exc
            if code in (status.NON_FINITE, status.OVERFLOW):
                raise NumericalError(f"numerical failure in CCL {operation}") from exc
            raise CollectiveFailure(f"CCL {operation} failed with {code.name}") from exc
        except ServingError:
            raise
        except (TypeError, ValueError, OverflowError) as exc:
            self._failed += 1
            raise InvalidRequest(f"invalid CCL {operation}: {exc}") from exc
        finally:
            self._active -= 1

    def _topology(self, group):
        if group.ranks == tuple(range(self.mesh.size)):
            return self._world
        if group.ranks not in self._topologies:
            self._topologies[group.ranks] = self._world.subset(group.ranks)
        return self._topologies[group.ranks]

    def _plan(self, group, request):
        key = group.ranks, request
        if key in self._plans:
            self._plans.move_to_end(key)
            return self._plans[key], True
        api = self._api
        graph = self._topology(group)
        plan = api.Plan.compile(graph, request, self._options)
        try:
            if self.transport.verify_plans:
                plan.verify()
            while len(self._plans) >= self.transport.plans:
                _, evicted = self._plans.popitem(last=False)
                self._evictions += 1
                evicted.close()
            self._plans[key] = plan
        except BaseException:
            plan.close()
            raise
        return plan, False

    def _execute(self, group, request, sources, label):
        with self._call(request.operation):
            plan, hit = self._plan(group, request)
            start = time.perf_counter_ns()
            result = plan.execute(sources)
            delta = time.perf_counter_ns() - start
            self._counters.add(group, label, plan.info, result.stats, delta, hit)
            return result.outputs

    def _replicas(self, outputs):
        if self.transport.check_replicas:
            state(all(np.array_equal(outputs[0], item) for item in outputs[1:]),
                  "CCL copies differ between ranks")
        return outputs[0]

    def _arrays(self, group, values, label, *, gathering=False):
        self._validate(group)
        inputs = bounded(values, "rank inputs", len(group), minimum=len(group))
        # A broadcast view may cost almost nothing until we materialize it.
        # Check every source and the gathered result before scanning any rank.
        sizes = [_size(x, label) for x in inputs]
        check(max(sizes) <= self.transport.rank_bytes,
              "rank input exceeds transport budget", ResourceLimit)
        check(sum(sizes) <= self.transport.total_bytes,
              "group inputs exceed transport budget", ResourceLimit)
        if gathering:
            check(sum(sizes) <= self.transport.rank_bytes,
                  "gather output exceeds rank budget", ResourceLimit)
        return [_matrix(x, label) for x in inputs]

    def sum(self, group, values, label):
        sources = self._arrays(group, values, label)
        shape = sources[0].shape
        check(all(value.shape == shape for value in sources), "all-reduce shapes differ")
        if len(group) == 1:
            return sources[0].copy()
        request = self._api.Request("all_reduce", np.float32, shape, overflow="reject")
        return self._replicas(self._execute(group, request, sources, label))

    def concat(self, group, values, label, *, axis=1):
        sources = self._arrays(group, values, label, gathering=True)
        axis = integer(axis, "gather axis", 0, 1)
        shape = list(sources[0].shape)
        check(all(value.shape[1-axis] == shape[1-axis] for value in sources),
              "all-gather shapes differ outside the partition")
        if len(group) == 1:
            return sources[0].copy()
        lengths = tuple(value.shape[axis] for value in sources)
        shape[axis] = sum(lengths)
        request = self._api.Request("all_gather", np.float32, shape, axis=axis, lengths=lengths)
        return self._replicas(self._execute(group, request, sources, label))

    def transfer(self, group, source, destination, value, label):
        self._validate(group)
        src = integer(source, "source", 0, len(group) - 1)
        dst = integer(destination, "destination", 0, len(group) - 1)
        check(src != dst, "pipeline transfer to the sender")
        check(_size(value, label) <= min(self.transport.total_bytes, self.transport.rank_bytes),
              "pipeline activation exceeds transport limit", ResourceLimit)
        request = self._api.Request("send_receive", np.float32, value.shape, root=src, destination=dst)
        sources = [None] * len(group)
        sources[src] = _matrix(value, label)
        return self._execute(group, request, sources, label)[dst]

    def scatter_rows(self, group, value, lengths, label):
        """Distribute hidden activations from the expert coordinator."""
        self._validate(group)
        check(_size(value, label) <= min(self.transport.rank_bytes, self.transport.total_bytes),
              "expert input exceeds communication budget", ResourceLimit)
        parts = bounded(lengths, "expert split lengths", len(group), minimum=len(group))
        parts = tuple(integer(size, "split extent", 0, len(value)) for size in parts)
        check(sum(parts) == len(value), "incorrect expert split extent")
        request = self._api.Request("scatter", np.float32, value.shape, lengths=parts)
        sources = [_matrix(value, label)] + [None] * (len(group) - 1)
        return self._execute(group, request, sources, label)

    def gather_rows(self, group, values, label):
        """Return independently weighted expert outputs to the coordinator."""
        sources = self._arrays(group, values, label, gathering=True)
        width = sources[0].shape[1]
        check(all(x.shape[1] == width for x in sources), "incorrect returned expert width")
        lengths = tuple(map(len, sources))
        request = self._api.Request("gather", np.float32, (sum(lengths), width), lengths=lengths)
        return self._execute(group, request, sources, label)[0]

    def exchange(self, group, owners, rows, experts, gates, compute, label):
        """Route packed rows and return results with the source token order restored."""
        sources = self._arrays(group, rows, label)
        width = sources[0].shape[1]
        check(width and all(value.shape[1] == width for value in sources), "different expert widths")
        check(callable(compute), "missing expert implementation")
        with self._call("expert exchange"):
            api = self._api
            routing = api.ExpertRouting(owners, experts, gates)
            check(routing.ranks == len(group), "wrong number of expert owners")
            graph = self._topology(group)
            with api.ExpertExchange(graph, routing, (width,), options=self._options,
                                    result_bytes=self.transport.total_bytes) as link:
                start = time.perf_counter_ns()
                outgoing = link.dispatch(sources)
                self._counters.add(group, label + "/dispatch", link.dispatch_info, outgoing.stats,
                                   time.perf_counter_ns() - start, False)
                outputs = []
                for rank, (part, inputs) in enumerate(zip(routing.targets, outgoing.outputs)):
                    local = np.empty_like(inputs)
                    for segment in part.slices:
                        if segment.start == segment.stop:
                            continue
                        region = segment.rows
                        produced = compute(rank, segment.expert, inputs[region])
                        array(produced, local[region].shape, "expert result", exact_dtype=np.float32)
                        local[region] = produced
                    outputs.append(local)
                start = time.perf_counter_ns()
                incoming = link.combine(outputs)
                self._counters.add(group, label + "/combine", link.return_info, incoming.stats,
                                   time.perf_counter_ns() - start, False)
                return incoming.outputs

    def snapshot(self, *, trace=False):
        self._ensure()
        metrics = self._counters.snapshot(trace=boolean(trace, "trace"))
        metrics.update(entries=len(self._plans), evictions=self._evictions, failures=self._failed,
                       subgroups=len(self._topologies), backend="aigpu_ccl_host")
        return metrics

    def close(self):
        if self._closed:
            return
        self._ensure()
        check(not self._active, "cannot close a running collective", Conflict)
        self._closed = True
        with ExitStack() as stack:
            stack.callback(self._world.close)
            for topology in self._topologies.values():
                stack.callback(topology.close)
            for plan in self._plans.values():
                stack.callback(plan.close)
            self._plans.clear()
            self._topologies.clear()

    def __copy__(self):
        raise TypeError("B2 CCL sessions cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("B2 CCL sessions cannot be copied")

    def __reduce__(self):
        raise TypeError("B2 CCL sessions cannot be serialized")

    def __enter__(self):
        self._ensure()
        return self

    def __exit__(self, *exc):
        self.close()
