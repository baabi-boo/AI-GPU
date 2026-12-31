# SPDX-License-Identifier: Apache-2.0
"""Deterministic, page-budgeted field partitioning with bounded search."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from aigpu_drm.tensor import Schema

from .._util import instance, integer
from ..shards import Box, ShardMap
from .capacity import Resources, Rule, Usage, _TICKS
from .placement import Field, Placement


class Infeasible(ValueError):
    """The current greedy prefix leaves no legal assignment for a field."""

    def __init__(self, name, used, room):
        self.name = name
        self.usage = used
        self.allowances = room
        super().__init__(f"no candidate for {name} after earlier field placements")


@dataclass(frozen=True, slots=True)
class Assignment:
    """An owner or split in logical axis units, with costs after placing this field."""

    name: str
    axis: int | None
    order: tuple[int, ...]
    lengths: tuple[int, ...]
    score: tuple[int, int, int]
    examined: int
    feasible: int

    def field(self, spec):
        if self.axis is None:
            return Field.owner(spec.shape, spec.scalar, len(self.lengths), self.order[0])
        boxes = [None] * len(self.lengths)
        cursor = 0
        for rank in self.order:
            length = self.lengths[rank]
            position = [0] * spec.rank
            shape = list(spec.shape)
            position[self.axis] = cursor
            shape[self.axis] = length
            cursor += length
            boxes[rank] = Box(tuple(position), tuple(shape))
        for rank, box in enumerate(boxes):
            if box is None:
                shape = list(spec.shape)
                shape[self.axis] = 0
                boxes[rank] = Box((0,) * spec.rank, tuple(shape))
        return Field(spec.scalar, ShardMap(spec.shape, tuple(boxes)))


def _supply(deadline, resources, base, limits, unit):
    result = []
    for rank, state, maximum in zip(resources.ranks, base, limits):
        available = deadline * rank.rate // _TICKS - state.logical
        result.append(min(maximum, max(0, available // unit)))
    return result


def _distribute(resources, base, limits, units, unit, order):
    """Assign equal-sized integer blocks by exact weighted water filling.

    Search for the smallest normalized completion threshold that can
    accommodate all requested blocks. Each rank gains at most one new
    block per tick. Break ties in the declared rank order.
    """
    if not units:
        return [0] * resources.size
    if sum(limits) < units:
        return None
    high = max(cap.cost(used.logical + count * unit)
               for cap, used, count in zip(resources.ranks, base, limits))
    low = 0
    while low < high:
        middle = (low + high) // 2
        if sum(_supply(middle, resources, base, limits, unit)) >= units:
            high = middle
        else:
            low = middle + 1
    chosen = _supply(high - 1, resources, base, limits, unit)
    options = _supply(high, resources, base, limits, unit)
    remaining = units - sum(chosen)
    for rank in order:
        if not remaining:
            break
        if chosen[rank] < options[rank]:
            chosen[rank] += 1
            remaining -= 1
    if remaining:
        raise RuntimeError("partition deadline does not cover requested blocks")
    return chosen


def _split(resources, states, spec, axis, quantum, order, tail_owner, allowance):
    units, extra = divmod(spec.shape[axis], quantum)
    stride = spec.nbytes // spec.shape[axis]
    tails = [0] * resources.size
    base = list(states)
    if extra:
        tails[tail_owner] = extra
        size = extra * stride
        if allowance[tail_owner] < size:
            return None
        base[tail_owner] = resources.admitted(tail_owner, states[tail_owner], spec, size)
        order = tuple(rank for rank in order if rank != tail_owner) + (tail_owner,)
    limits = [0] * resources.size
    unit = stride * quantum
    for i in order:
        limits[i] = (allowance[i] - tails[i] * stride) // unit
    blocks = _distribute(resources, base, limits, units, unit, order)
    if blocks is None:
        return None
    lengths = tuple(count * quantum + tail for count, tail in zip(blocks, tails))
    # The residual does not allocate a separate object. Apply the
    # complete field once to the original packing prefix.
    updated = tuple(resources.admitted(i, state, spec, lengths[i] * stride)
                    for i, state in enumerate(states))
    return order, lengths, updated


def _choose(name, spec, rule, resources, states):
    options, order = rule.resolve(spec, resources.size)
    room = tuple(resources.allowance(rank, state, spec) for rank, state in enumerate(states))
    best = None
    cost = None
    examined = feasible = 0
    for axis in options:
        owners = order if axis is None or spec.shape[axis] % rule.quantum else (None,)
        for owner in owners:
            examined += 1
            if axis is None:
                if room[owner] < spec.nbytes:
                    continue
                placed = list(states)
                placed[owner] = resources.admitted(owner, states[owner], spec, spec.nbytes)
                next_states = tuple(placed)
                lengths = tuple(int(i == owner) for i in range(resources.size))
                ranks = (owner,)
            else:
                result = _split(resources, states, spec, axis, rule.quantum, order, owner, room)
                if result is None:
                    continue
                ranks, lengths, next_states = result
            feasible += 1
            score = resources.score(next_states)
            if cost is None or score < cost:
                best = axis, ranks, lengths, next_states
                cost = score
    if best is None:
        raise Infeasible(name, states, room)
    axis, ranks, lengths, next_states = best
    return Assignment(name, axis, ranks, lengths, cost, examined, feasible), next_states


@dataclass(frozen=True, slots=True, init=False)
class PartitionPlan:
    """Greedy placement in packing order. Earlier assignments are never silently revised.

    Bound the number of field/rank candidates before searching. For
    each candidate, the integer block allocator minimizes its peak
    weighted logical load under the current page and object constraints.
    A different choice on an earlier field could admit a larger model.
    """

    placement: Placement
    resources: Resources
    assignments: tuple[Assignment, ...]
    usage: tuple[Usage, ...]
    visits: int

    def __init__(self, schema, resources, rules=None, *, visits=1 << 18):
        instance(schema, Schema, "schema")
        count = instance(resources, Resources, "resources").size
        if len(schema) * count > 32768:
            raise ValueError("too many rank boxes in placement")
        if rules is None:
            rules = {}
        instance(rules, Mapping, "rules")
        if len(rules) > len(schema) or set(rules) - set(schema):
            raise ValueError("unknown field in partition rules")
        bound = integer(visits, "candidate visits", 1 << 23, 1)
        policies = {}
        charged = 0
        for name, spec in schema.items():
            default = Rule() if spec.rank else Rule((None,))
            rule = instance(rules.get(name, default), Rule, "partition rule")
            axes, order = rule.resolve(spec, count)
            candidates = sum(len(order) if axis is None or spec.shape[axis] % rule.quantum else 1
                             for axis in axes)
            charged += candidates * count
            if charged > bound:
                raise ValueError("placement search exceeds the candidate visit limit")
            policies[name] = rule
        states = (Usage(),) * count
        assignments = []
        fields = {}
        for name, spec in schema.items():
            assignment, states = _choose(name, spec, policies[name], resources, states)
            assignments.append(assignment)
            fields[name] = assignment.field(spec)
        placement = Placement(fields)
        for i, state in enumerate(states):
            state.verify(placement.local(i), resources.ranks[i], resources.packing[i])
        object.__setattr__(self, "placement", placement)
        object.__setattr__(self, "resources", resources)
        object.__setattr__(self, "assignments", tuple(assignments))
        object.__setattr__(self, "usage", states)
        object.__setattr__(self, "visits", charged)

    @property
    def score(self):
        return self.resources.score(self.usage)

    def upload(self, rank, lease, arrays, *, bits=False):
        """Pack local arrays with the exact options used by the storage model."""
        local = self.placement.local(rank)
        return local.upload(lease, arrays, options=self.resources.packing[local.rank], bits=bits)
