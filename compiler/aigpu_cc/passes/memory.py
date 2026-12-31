# SPDX-License-Identifier: Apache-2.0
"""Aligned, lifetime-aware interval allocation with an independent overlap check."""

from __future__ import annotations

from bisect import bisect_left, insort
from dataclasses import dataclass, field
import heapq
from types import MappingProxyType
from typing import Mapping

from ..ir import Graph, InvalidIR, Tensor
from ..ir.types import MAX_ADDRESS, integer
from .liveness import Lifetime, StoragePolicy, lifetimes


class CapacityError(InvalidIR):
    """No valid memory placement meets the requested bound."""


class FreeList:
    def __init__(self):
        self._by_start: list[tuple[int, int]] = []
        self._by_size: list[tuple[int, int]] = []
        self.high = 0

    def _insert(self, offset: int, size: int):
        if size:
            insort(self._by_start, (offset, size))
            insort(self._by_size, (size, offset))

    def _remove(self, offset: int, size: int):
        self._by_start.pop(bisect_left(self._by_start, (offset, size)))
        self._by_size.pop(bisect_left(self._by_size, (size, offset)))

    def allocate(self, extent: int) -> int:
        position = bisect_left(self._by_size, (extent, 0))
        if position == len(self._by_size):
            start = self.high
            self.high += extent
            return start
        size, start = self._by_size[position]
        self._remove(start, size)
        self._insert(start + extent, size - extent)
        return start

    def release(self, start: int, extent: int):
        index = bisect_left(self._by_start, (start, 0))
        if index < len(self._by_start):
            right, size = self._by_start[index]
            if start + extent > right:
                raise InvalidIR("overlapping storage returned to allocator")
            if start + extent == right:
                self._remove(right, size)
                extent += size
        if index > 0:
            left, size = self._by_start[index - 1]
            if left + size > start:
                raise InvalidIR("overlapping storage returned to allocator")
            if left + size == start:
                self._remove(left, size)
                start = left
                extent += size
        if start + extent == self.high:
            self.high = start
        else:
            self._insert(start, extent)


@dataclass(frozen=True, slots=True)
class Slot:
    lifetime: Lifetime
    offset: int

    @property
    def end(self) -> int:
        return self.offset + self.lifetime.size

    @property
    def name(self) -> str:
        return self.lifetime.name

    @property
    def span(self) -> slice:
        return slice(self.offset, self.end)


def _check_interference(slots: tuple[Slot, ...], policy: StoragePolicy) -> int:
    events = []
    for slot in slots:
        life = slot.lifetime
        if not life.owns_storage:
            continue
        address = slot.offset
        end = address + policy.round_up(life.size)
        # Retirement at step t frees the range before admissions at t.
        events.append((life.start, 1, address, end, life.name))
        events.append((life.end + 1, -1, address, end, life.name))
    active = []
    total = 0
    peak = 0
    for _, action, address, end, name in sorted(events):
        key = (address, end, name)
        index = bisect_left(active, key)
        total += action * (end - address)
        if action < 0:
            if index == len(active) or active[index] != key:
                raise InvalidIR(f"{name}: freeing an inactive allocation")
            active.pop(index)
            continue
        if ((index > 0 and active[index - 1][1] > address)
                or (index < len(active) and active[index][0] < end)):
            raise InvalidIR(f"{name}: byte range overlaps another live definition")
        active.insert(index, key)
        peak = max(peak, total)
    if total or active:
        raise InvalidIR("unbalanced allocation timeline")
    return peak


@dataclass(frozen=True, slots=True)
class MemoryPlan:
    graph: Graph
    policy: StoragePolicy
    slots: tuple[Slot, ...]
    nbytes: int
    live_peak: int = field(init=False)
    storage: Mapping[str, Slot] = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        if type(self.graph) is not Graph or type(self.policy) is not StoragePolicy:
            raise InvalidIR("expected a graph and storage policy")
        if type(self.slots) is not tuple or not all(type(s) is Slot for s in self.slots):
            raise InvalidIR("expected immutable storage slot assignments")
        expected = lifetimes(self.graph, self.policy)
        if tuple(s.lifetime for s in self.slots) != expected:
            raise InvalidIR("allocation lifetimes do not match the graph")
        integer(self.nbytes, "arena size", 1, MAX_ADDRESS)
        if self.nbytes > self.policy.max_bytes:
            raise CapacityError(f"arena requires {self.nbytes} bytes, budget is {self.policy.max_bytes}")
        storage = {}
        high = 0
        for slot in self.slots:
            life = slot.lifetime
            integer(slot.offset, "allocation offset", 0, MAX_ADDRESS)
            if slot.offset % self.policy.alignment or slot.end > self.nbytes:
                raise InvalidIR(f"{slot.name}: unaligned or out-of-bounds storage")
            if life.owns_storage:
                high = max(high, slot.offset + self.policy.round_up(life.size))
            else:
                owner = storage[life.root]
                if slot.offset != owner.offset + life.displacement or slot.end > owner.end:
                    raise InvalidIR(f"{slot.name}: alias disagrees with its allocation")
                if life.start < owner.lifetime.start or life.end > owner.lifetime.end:
                    raise InvalidIR(f"{slot.name}: alias outlives its allocation")
            storage[slot.name] = slot
        if high != self.nbytes:
            raise InvalidIR(f"allocation extent {high} differs from arena size {self.nbytes}")
        object.__setattr__(self, "live_peak", _check_interference(self.slots, self.policy))
        object.__setattr__(self, "storage", MappingProxyType(storage))

    @property
    def fragmentation(self) -> int:
        return self.nbytes - self.live_peak

    @property
    def view_count(self) -> int:
        return sum(not slot.lifetime.owns_storage for slot in self.slots)

    @property
    def unique_bytes(self) -> int:
        return sum(slot.lifetime.size for slot in self.slots if slot.lifetime.owns_storage)

    def pack(self, inputs: Mapping[str, Tensor], *, max_bytes: int = 256 << 20) -> bytearray:
        """Place external inputs and immutable constants in a fresh launch image."""
        integer(max_bytes, "packing budget", 1, MAX_ADDRESS)
        if self.nbytes > max_bytes:
            raise CapacityError(f"packing {self.nbytes} bytes exceeds the host budget")
        values = self.graph.bindings(inputs)
        arena = bytearray(self.nbytes)
        for name, tensor in values.items():
            arena[self.storage[name].span] = tensor.data
        return arena

    def read(self, arena: bytes | bytearray, name: str) -> Tensor:
        if not isinstance(arena, (bytes, bytearray)) or len(arena) != self.nbytes:
            raise InvalidIR("arena length mismatch")
        if name not in self.storage:
            raise InvalidIR(f"no slot for {name!r}")
        return Tensor(self.graph.types[name], bytes(arena[self.storage[name].span]))

    def unpack(self, arena: bytes | bytearray) -> dict[str, Tensor]:
        return {name: self.read(arena, name) for name in self.graph.outputs}

    def describe(self) -> dict:
        return {
            "bytes": self.nbytes,
            "alignment": self.policy.alignment,
            "live_peak": self.live_peak,
            "unique_bytes": self.unique_bytes,
            "views": self.view_count,
            "allocations": [
                {
                    "name": slot.name,
                    "root": slot.lifetime.root,
                    "offset": slot.offset,
                    "size": slot.lifetime.size,
                    "first": slot.lifetime.start,
                    "last": slot.lifetime.end,
                }
                for slot in self.slots
            ],
        }


def plan_memory(graph: Graph, policy: StoragePolicy = StoragePolicy()) -> MemoryPlan:
    lives = lifetimes(graph, policy)
    free = FreeList()
    expires = []
    placed = {}
    high = 0
    for life in lives:
        if life.owns_storage:
            while expires and expires[0][0] < life.start:
                _, offset, capacity = heapq.heappop(expires)
                free.release(offset, capacity)
            capacity = policy.round_up(life.size)
            offset = free.allocate(capacity)
            high = max(high, offset + capacity)
            if high > policy.max_bytes:
                raise CapacityError(f"{life.name}: arena needs {high} bytes, budget is {policy.max_bytes}")
            heapq.heappush(expires, (life.end, offset, capacity))
        else:
            offset = placed[life.root].offset + life.displacement
        placed[life.name] = Slot(life, offset)
    return MemoryPlan(graph, policy, tuple(placed.values()), high)
