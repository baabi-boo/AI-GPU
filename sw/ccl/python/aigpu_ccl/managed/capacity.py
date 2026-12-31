# SPDX-License-Identifier: Apache-2.0
"""Page-aware storage and per-field partition constraints for a private rank group."""

from __future__ import annotations

from dataclasses import dataclass

from aigpu_drm import ImageLimits, PAGE_BYTES
from aigpu_drm.tensor import Packing

from .. import _abi
from .._util import axis_index, instance, integer, sequence


_TICKS = 1 << 20


def _align(value, alignment):
    return ((value + alignment - 1) // alignment) * alignment


def _pages(value):
    return _align(value, PAGE_BYTES)


@dataclass(frozen=True, slots=True)
class Capacity:
    """Available page-aligned bytes and relative rate for assigning logical work.

    A zero-byte member participates in the protocol without receiving
    any fields. The rate is a caller estimate, independent of link cost.
    """

    bytes: int
    rate: int = 1
    objects: int = ImageLimits().bindings

    def __post_init__(self):
        size = integer(self.bytes, "capacity bytes", ImageLimits().storage_bytes)
        if size % PAGE_BYTES:
            raise ValueError("rank capacity must consist of complete pages")
        object.__setattr__(self, "bytes", size)
        object.__setattr__(self, "rate", integer(self.rate, "rank rate", _TICKS, 1))
        object.__setattr__(self, "objects", integer(self.objects, "slab count", ImageLimits().bindings))

    def cost(self, logical_bytes):
        return (logical_bytes * _TICKS + self.rate - 1) // self.rate


@dataclass(frozen=True, slots=True)
class Usage:
    """Next-fit packing state after an ASCII-ordered prefix of the field names."""

    logical: int = 0
    padding: int = 0
    closed: int = 0
    tail: int = 0
    objects: int = 0

    @property
    def storage(self):
        return self.closed + _pages(self.tail)

    @property
    def slack(self):
        return self.storage - self.logical - self.padding

    def _start(self, spec, options):
        return _align(self.tail, max(spec.scalar.width, options.alignment))

    def allowance(self, spec, capacity, options):
        """Maximum contiguous field bytes remaining in any legal next placement.

        A next-fit pack starts a new slab only when extending the
        current one would exceed the configured per-slab limit.
        """
        room = min(capacity.bytes, options.storage)
        room -= room % PAGE_BYTES
        remaining = min(options.slab, room - self.closed)
        present = remaining - self._start(spec, options) if self.tail else 0
        extra = 0
        if self.objects < capacity.objects:
            extra = min(options.slab, room - self.storage)
        return max(present, extra, 0)

    def append(self, spec, size, capacity, options):
        """Account for one nonempty local tensor using PackingPlan's exact layout."""
        if not size:
            return self
        if size > self.allowance(spec, capacity, options):
            raise ValueError("field exceeds remaining storage")
        start = self._start(spec, options)
        if not self.tail or start + size > options.slab:
            return Usage(self.logical + size, self.padding, self.storage, size, self.objects + 1)
        return Usage(self.logical + size, self.padding + start - self.tail, self.closed,
                     start + size, self.objects)

    def verify(self, local, capacity, options):
        """Cross-check the planner against the actual rank packer before publication."""
        plan = local.packing(options)
        if plan is None:
            if self != Usage():
                raise RuntimeError("nontrivial charges for empty rank")
            return
        if (self.storage > capacity.bytes or self.objects > capacity.objects
                or len(plan.slabs) != self.objects or plan.storage != self.storage
                or plan.slabs[-1].bytes != self.tail or plan.padding != self.padding
                or plan.schema.logical_bytes != self.logical):
            raise RuntimeError("planned physical bytes differ from actual packing")


@dataclass(frozen=True, slots=True)
class Rule:
    """Ordered split-axis candidates. None permits complete ownership by one rank.

    Only the last block may have a residual extent below the requested
    quantum. The eligible rank sequence also specifies the block order,
    except that the owner of a residual block comes last.
    """

    axes: tuple[int | None, ...] = (0,)
    quantum: int = 1
    ranks: tuple[int, ...] | None = None

    def __post_init__(self):
        axes = sequence(self.axes, "candidate axes", _abi.MAX_DIMENSIONS + 1, 1)
        axes = tuple(None if value is None else integer(value, "axis", _abi.MAX_DIMENSIONS - 1,
                                                        -_abi.MAX_DIMENSIONS) for value in axes)
        if len(set(axes)) != len(axes):
            raise ValueError("duplicate candidate axis")
        quantum = integer(self.quantum, "split quantum", (1 << 31) - 1, 1)
        if quantum != 1 and axes == (None,):
            raise ValueError("a whole-field rule cannot use a split quantum")
        object.__setattr__(self, "axes", axes)
        object.__setattr__(self, "quantum", quantum)
        if self.ranks is not None:
            ranks = sequence(self.ranks, "eligible ranks", minimum=1)
            selected = tuple(integer(rank, "eligible rank", _abi.MAX_RANKS - 1) for rank in ranks)
            if len(set(selected)) != len(selected):
                raise ValueError("duplicate eligible rank")
            object.__setattr__(self, "ranks", selected)

    @classmethod
    def owner(cls, rank):
        return cls((None,), ranks=(rank,))

    def resolve(self, spec, size):
        if not spec.rank and self.axes != (None,):
            raise ValueError("a scalar requires a whole-field rule")
        if spec.rank > _abi.MAX_DIMENSIONS:
            raise ValueError("tensor exceeds the CCL dimension limit")
        order = tuple(range(size)) if self.ranks is None else self.ranks
        if any(rank >= size for rank in order):
            raise ValueError("an eligible rank is outside the group")
        axes = tuple(None if axis is None else axis_index(axis, spec.rank) for axis in self.axes)
        if len(set(axes)) != len(axes):
            raise ValueError("duplicate normalized axis")
        return axes, order


@dataclass(frozen=True, slots=True)
class Resources:
    """Candidate placement limits. Each rank may use a distinct packing policy."""

    ranks: tuple[Capacity, ...]
    packing: tuple[Packing, ...] | Packing = Packing()

    def __post_init__(self):
        items = sequence(self.ranks, "rank capacities", minimum=1)
        budgets = tuple(instance(i, Capacity, "capacity") for i in items)
        if isinstance(self.packing, Packing):
            options = (self.packing,) * len(budgets)
        else:
            rows = sequence(self.packing, "rank packing", len(budgets), len(budgets))
            options = tuple(instance(v, Packing, "rank packing") for v in rows)
        object.__setattr__(self, "ranks", budgets)
        object.__setattr__(self, "packing", options)

    @property
    def size(self):
        return len(self.ranks)

    def allowance(self, rank, state, spec):
        return state.allowance(spec, self.ranks[rank], self.packing[rank])

    def admitted(self, rank, state, spec, length):
        return state.append(spec, length, self.ranks[rank], self.packing[rank])

    def score(self, states):
        """Minimize maximum normalized logical load, then storage, then slab count."""
        load = max(rank.cost(state.logical) for rank, state in zip(self.ranks, states))
        total = sum(state.storage for state in states)
        return load, total, sum(state.objects for state in states)
