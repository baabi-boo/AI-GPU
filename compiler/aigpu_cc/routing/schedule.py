# SPDX-License-Identifier: Apache-2.0
"""Deterministic row packing for a fixed-width heterogeneous adapter workload."""

from __future__ import annotations

from array import array
from dataclasses import dataclass, field
import hashlib
from pathlib import Path
from types import MappingProxyType

from .. import rv64
from ..adapters.lower import graph_work
from ..ir import InvalidIR
from ..ir.types import integer
from ..training.state import bind
from . import evidence
from .batch import Batcher, Item, _validated
from .oracle import Budget
from .resident import Model
from .verify import Check, check, execute, replay


def _ordered(items, capacity):
    """Preserve FIFO order, flushing a partial batch before a request that cannot fit."""
    packed = []
    remaining = 0
    for item in items:
        if item.rows > remaining:
            packed.append([])
            remaining = capacity
        packed[-1].append(item)
        remaining -= item.rows
    return tuple(tuple(batch) for batch in packed)


def _compact(items, capacity):
    """First-fit decreasing, using subtree free-space maxima to find the earliest fit."""
    width = 1 << (len(items)-1).bit_length()
    space = [0]*(width*2)
    packed = []
    for item in sorted(items, key=lambda item: -item.rows):
        if space[1] < item.rows:
            leaf = width+len(packed)
            packed.append([])
            space[leaf] = capacity
        else:
            leaf = 1
            while leaf < width:
                leaf *= 2
                if space[leaf] < item.rows:
                    leaf += 1
        packed[leaf-width].append(item)
        space[leaf] -= item.rows
        while leaf > 1:
            leaf //= 2
            space[leaf] = max(space[2*leaf], space[2*leaf+1])
    return tuple(tuple(batch) for batch in packed)


def _optimal(items, capacity, max_states):
    """Subset DP minimizes (number of batches, used rows in the last batch).

    For the same subset an earlier state in that order dominates every
    later one after appending any single item. Every packing admits a
    client permutation that achieves its batch count or better with
    greedy sequential packing. Thus it suffices to retain one state
    and one predecessor decision per subset.
    """
    n = len(items)
    if n >= max_states.bit_length():
        raise InvalidIR(f"exact packing needs 2**{n} states, above the configured {max_states}")
    size = 1 << n
    # At most twenty items under the hard state limit. Keep subset
    # storage compact and avoid retaining a permutation at every state.
    calls = bytearray(size)
    used = array("Q", [0])*size
    parent = bytearray(size)
    widths = tuple(item.rows for item in items)
    calls[0] = 1
    for subset in range(1, size):
        best, tail = n+1, 0
        candidates = subset
        while candidates:
            bit = candidates & -candidates
            candidates -= bit
            i = bit.bit_length()-1
            smaller = subset ^ bit
            count = calls[smaller]
            occupied = used[smaller]+widths[i]
            if occupied > capacity:
                count += 1
                occupied = widths[i]
            if count < best or (count == best and occupied < tail):
                best, tail = count, occupied
                parent[subset] = i
        calls[subset] = best
        used[subset] = tail
    sequence = []
    current = size-1
    while current:
        i = parent[current]
        sequence.append(items[i])
        current ^= 1 << i
    return _ordered(reversed(sequence), capacity)


@dataclass(frozen=True, slots=True)
class RunBudget:
    """Bound materialized requests, checks and private results across a whole schedule."""

    max_batches: int = 512
    max_retained_bytes: int = 512 << 20
    max_graph_work: int = 2_000_000_000
    max_oracle_work: int = 2_000_000_000

    def __post_init__(self):
        integer(self.max_batches, "number of launches", 1, 65536)
        for name in ("max_retained_bytes", "max_graph_work", "max_oracle_work"):
            integer(getattr(self, name), name, 1, (1 << 63)-1)

    def admit(self, schedule):
        plan = schedule.batcher.plan
        calls = len(schedule.packs)
        integer(calls, "batch count", 1, self.max_batches)
        result_size = sum(plan.graph.types[k].nbytes for k in plan.graph.outputs)
        # Charge each shared client input afresh, plus a full padded
        # copy of outputs for the sliced responses. The resident tables
        # are referenced by every call and held once.
        volume = plan.table_bytes+calls*(plan.request_bytes+2*result_size)
        if volume > self.max_retained_bytes:
            raise InvalidIR("retained schedule tensor bytes exceed the admission limit")
        if calls*graph_work(plan.graph) > self.max_graph_work:
            raise InvalidIR("packed graph interpreter work exceeds the schedule limit")


@dataclass(frozen=True, slots=True, init=False)
class Schedule:
    """A packing decision, independent of slot contents and runtime inputs shared by all clients."""

    batcher: Batcher = field(repr=False)
    items: tuple[Item, ...] = field(repr=False)
    packs: tuple[tuple[Item, ...], ...] = field(repr=False)
    strategy: str
    lower_bound: int
    states: int

    def __init__(self, batcher, items, *, strategy="ordered", max_states=65536):
        sequence = _validated(batcher, items)
        integer(max_states, "packing states", 1, 1 << 20)
        if type(strategy) is not str or strategy not in ("ordered", "compact", "exact"):
            raise InvalidIR("packing strategy must be ordered, compact or exact")
        capacity = batcher.proof.capacity
        total = sum(item.rows for item in sequence)
        minimum = max((total+capacity-1)//capacity, sum(2*i.rows > capacity for i in sequence))
        states = 0
        if strategy == "ordered":
            packs = _ordered(sequence, capacity)
        else:
            packs = _compact(sequence, capacity)
            if strategy == "exact" and len(packs) > minimum:
                packs = _optimal(sequence, capacity, max_states)
                states = 1 << len(sequence)
                minimum = len(packs)
        object.__setattr__(self, "batcher", batcher)
        object.__setattr__(self, "items", sequence)
        object.__setattr__(self, "packs", packs)
        object.__setattr__(self, "strategy", strategy)
        object.__setattr__(self, "lower_bound", minimum)
        object.__setattr__(self, "states", states)

    @property
    def rows(self):
        return sum(item.rows for item in self.items)

    @property
    def padding(self):
        return len(self.packs)*self.batcher.proof.capacity-self.rows

    @property
    def proven_optimal(self):
        return len(self.packs) == self.lower_bound

    def describe(self):
        return {
            "plan_sha256": self.batcher.plan.digest, "strategy": self.strategy,
            "capacity": self.batcher.proof.capacity, "clients": len(self.items),
            "calls": len(self.packs), "rows": self.rows, "padding": self.padding,
            "lower_bound": self.lower_bound, "proven_optimal": self.proven_optimal,
            "subset_states": self.states, "client_bytes": sum(i.nbytes for i in self.items),
            "packed_request_bytes": self.batcher.plan.request_bytes*len(self.packs),
            "order": [[item.key for item in pack] for pack in self.packs],
        }

    def batches(self, model, *, shared=None):
        """Pin the revision and shared tensors before yielding the first assembled request."""
        if type(model) is not Model or model.plan is not self.batcher.plan:
            raise InvalidIR("schedule and resident image must share a compiled plan")
        fixed = bind({} if shared is None else shared, self.batcher.shared, "shared source")
        for items in self.packs:
            yield self.batcher.pack(model, items, shared=fixed)

    def verify(self, model, *, shared=None, tolerance=rv64.Tolerance(), budget=Budget(),
               limits=RunBudget()):
        """Check each packed batch on the host, preserving client order in the response."""
        def submit(request, index):
            return check(request, tolerance=tolerance, budget=budget)
        return Completed(self, model, shared, submit, budget, limits)

    def run(self, model, module, session, directory, *, shared=None, tolerance=rv64.Tolerance(),
            budget=Budget(), limits=RunBudget(), timeout_s=300):
        """Launch and independently verify every batch, retaining separate device archives."""
        root = Path(directory)
        if root.exists():
            raise InvalidIR("schedule evidence requires a new destination directory")
        if type(module) is not rv64.Module or module.plan.source != self.batcher.plan.graph:
            raise InvalidIR("native module must compile the same routing plan")
        if type(session) is not rv64.Session:
            raise InvalidIR("expected an open native session")

        def submit(request, index):
            if index == 0:
                root.mkdir(mode=0o700)
            return execute(request, module, session, root / f"batch-{index}", tolerance=tolerance,
                           budget=budget, timeout_s=timeout_s)

        result = Completed(self, model, shared, submit, budget, limits)
        evidence.publish(root, result)
        return result

    def replay(self, model, module, directory, *, expected_sha256, shared=None,
               tolerance=rv64.Tolerance(), budget=Budget(), limits=RunBudget()):
        """Recheck the exact recorded client order, split points, tensors and per-launch evidence."""
        if type(model) is not Model or model.plan is not self.batcher.plan:
            raise InvalidIR("schedule and resident image must share a compiled plan")
        if type(module) is not rv64.Module or module.plan.source != model.plan.graph:
            raise InvalidIR("native module must compile the same routing plan")
        pins = evidence.read(directory, expected_sha256, self, model, module)

        def submit(request, index):
            path, request_id, run_id = pins[index]
            if request.digest != request_id:
                raise InvalidIR(f"batch {index}: replay inputs differ from the response")
            return replay(request, module, path, expected_sha256=run_id, tolerance=tolerance, budget=budget)

        result = Completed(self, model, shared, submit, budget, limits)
        if result.digest != expected_sha256:
            raise InvalidIR("reconstructed client response differs from the recorded evidence")
        return result


@dataclass(frozen=True, slots=True, init=False)
class Completed:
    """All-or-error delivery with evidence retained per packed invocation."""

    schedule: Schedule
    model: Model = field(repr=False)
    checks: tuple[Check, ...] = field(repr=False)
    outputs: MappingProxyType = field(repr=False)

    def __init__(self, schedule, model, shared, submit, budget, limits):
        from .oracle import estimate
        if type(schedule) is not Schedule or type(limits) is not RunBudget:
            raise InvalidIR("expected a routing schedule and a run budget")
        limits.admit(schedule)
        batches = tuple(schedule.batches(model, shared=shared))
        work = 0
        for batch in batches:
            work += estimate(batch.request, budget=budget).work
            if work > limits.max_oracle_work:
                raise InvalidIR("independent projection work exceeds the schedule limit")
        checks = []
        pending = {}
        for index, batch in enumerate(batches):
            result = submit(batch.request, index)
            pieces = batch.deliver(result)
            pending.update(pieces)
            checks.append(result)
        ordered = {item.key: MappingProxyType(pending[item.key]) for item in schedule.items}
        object.__setattr__(self, "schedule", schedule)
        object.__setattr__(self, "model", model)
        object.__setattr__(self, "checks", tuple(checks))
        object.__setattr__(self, "outputs", MappingProxyType(ordered))

    @property
    def digest(self):
        return hashlib.sha256(evidence.encode(self)).hexdigest()

    def describe(self):
        return {
            "model_sha256": self.model.digest, "schedule": self.schedule.describe(),
            "response_sha256": self.digest,
            "checks": [entry.describe() for entry in self.checks],
            "outputs": {client: {key: value.digest() for key, value in record.items()}
                        for client, record in self.outputs.items()},
        }
