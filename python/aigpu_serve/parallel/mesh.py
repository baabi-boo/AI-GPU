# SPDX-License-Identifier: Apache-2.0
"""Logical tensor, expert and pipeline ranks and uneven partitions."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from itertools import islice

from ..errors import InvalidModel, InvalidRequest, check, integer, state


RANK_LIMIT = 128


def bounded(values, name, limit, *, minimum=1):
    check(not isinstance(values, (str, bytes, bytearray, dict, set, frozenset)),
          f"expected ordered {name}")
    try:
        items = tuple(islice(values, limit + 1))
    except TypeError as exc:
        raise InvalidRequest(f"expected a sequence of {name}") from exc
    check(minimum <= len(items) <= limit, f"expected {minimum} to {limit} {name}")
    return items


@dataclass(frozen=True, slots=True, order=True)
class Interval:
    """Half-open range. Empty shards are meaningful for small decode batches."""

    start: int
    stop: int

    def __post_init__(self):
        object.__setattr__(self, "start", integer(self.start, "interval start", 0))
        object.__setattr__(self, "stop", integer(self.stop, "interval stop", self.start))

    def __len__(self):
        return self.stop - self.start

    def __contains__(self, index):
        return self.start <= index < self.stop

    @property
    def slice(self):
        return slice(self.start, self.stop)

    def intersect(self, other):
        check(isinstance(other, Interval), "expected a range")
        start = max(self.start, other.start)
        return Interval(start, max(start, min(self.stop, other.stop)))

    def expand(self, stride):
        unit = integer(stride, "stride", 1)
        return Interval(self.start * unit, self.stop * unit)

    def relative(self, origin):
        base = integer(origin, "origin", 0, self.start)
        return Interval(self.start - base, self.stop - base)

    def split(self, parts):
        count = integer(parts, "parts", 1, RANK_LIMIT)
        width, extra = divmod(len(self), count)
        start = self.start
        intervals = []
        for rank in range(count):
            stop = start + width + int(rank < extra)
            intervals.append(Interval(start, stop))
            start = stop
        state(start == self.stop, "partition does not cover interval")
        return tuple(intervals)


def partition(size, ranks, *, unit=1):
    """Partition a packed dimension without breaking any indivisible unit."""
    total = integer(size, "dimension")
    unit = integer(unit, "partition unit", 1)
    check(total % unit == 0, "dimension must be divisible by unit")
    pieces = Interval(0, total // unit).split(ranks)
    return pieces if unit == 1 else tuple(piece.expand(unit) for piece in pieces)


@dataclass(frozen=True, slots=True, order=True)
class Coordinate:
    stage: int
    owner: int
    lane: int

    def __post_init__(self):
        for name in ("stage", "owner", "lane"):
            object.__setattr__(self, name, integer(getattr(self, name), name, 0, RANK_LIMIT - 1))


@dataclass(frozen=True, slots=True)
class Group:
    """Ordered world ranks. Local CCL indices are positions in this tuple."""

    axis: str
    ranks: tuple[int, ...]

    def __post_init__(self):
        check(self.axis in ("tensor", "expert", "pipeline", "world"), "unknown mesh axis")
        members = tuple(integer(rank, "rank", 0, RANK_LIMIT - 1)
                        for rank in bounded(self.ranks, "group ranks", RANK_LIMIT))
        check(len(members) == len(set(members)), "duplicate rank in group")
        object.__setattr__(self, "ranks", members)

    def __len__(self):
        return len(self.ranks)

    def local(self, rank):
        index = integer(rank, "rank", 0, RANK_LIMIT - 1)
        check(index in self.ranks, "rank is outside the group")
        return self.ranks.index(index)

    def world(self, rank):
        return self.ranks[integer(rank, "local rank", 0, len(self) - 1)]


@dataclass(frozen=True, slots=True)
class Mesh:
    tensor: int = 1
    expert: int = 1
    pipeline: int = 1
    ordering: tuple[int, ...] | None = None

    def __post_init__(self):
        for axis in ("tensor", "expert", "pipeline"):
            object.__setattr__(self, axis, integer(getattr(self, axis), axis, 1, RANK_LIMIT))
        check(self.size <= RANK_LIMIT, "mesh exceeds the CCL world size limit")
        if self.ordering is None:
            order = tuple(range(self.size))
        else:
            values = bounded(self.ordering, "rank indices", self.size, minimum=self.size)
            order = tuple(integer(rank, "world rank", 0, self.size - 1) for rank in values)
            check(len(set(order)) == self.size, "mesh order must be a permutation")
        object.__setattr__(self, "ordering", order)

    @property
    def size(self):
        return self.tensor * self.expert * self.pipeline

    @property
    def world(self):
        return Group("world", self.ordering)

    def validate(self, config):
        check(self.pipeline <= config.layers, "pipeline needs at least one layer per stage", InvalidModel)
        check(self.tensor <= config.hidden and self.tensor <= config.vocab,
              "too many tensor ranks for model width or vocabulary", InvalidModel)
        if self.expert > 1:
            check(config.mixture is not None and any(config.uses_experts(i) for i in range(config.layers)),
                  "expert parallelism requires active expert layers", InvalidModel)
            check(self.expert <= config.mixture.experts, "too many owners for routed experts", InvalidModel)
        return self

    def rank(self, stage, owner=0, lane=0):
        stage = integer(stage, "stage", 0, self.pipeline - 1)
        owner = integer(owner, "expert owner", 0, self.expert - 1)
        lane = integer(lane, "tensor lane", 0, self.tensor - 1)
        return self.ordering[(stage * self.expert + owner) * self.tensor + lane]

    def locate(self, rank):
        index = self.ordering.index(integer(rank, "world rank", 0, self.size - 1))
        position, lane = divmod(index, self.tensor)
        stage, owner = divmod(position, self.expert)
        return Coordinate(stage, owner, lane)

    def tensors(self, stage, owner=0):
        return Group("tensor", tuple(self.rank(stage, owner, i) for i in range(self.tensor)))

    def experts(self, stage, lane=0):
        return Group("expert", tuple(self.rank(stage, i, lane) for i in range(self.expert)))

    def stages(self, owner=0, lane=0):
        return Group("pipeline", tuple(self.rank(i, owner, lane) for i in range(self.pipeline)))

    def groups(self, axis):
        if axis == "tensor":
            return tuple(self.tensors(s, e) for s in range(self.pipeline) for e in range(self.expert))
        if axis == "expert":
            return tuple(self.experts(s, t) for s in range(self.pipeline) for t in range(self.tensor))
        if axis == "pipeline":
            return tuple(self.stages(e, t) for e in range(self.expert) for t in range(self.tensor))
        check(axis == "world", "unknown mesh axis")
        return (self.world,)

    def as_record(self):
        return {**asdict(self), "ranks": self.size,
                "groups": {axis: [group.ranks for group in self.groups(axis)]
                           for axis in ("pipeline", "tensor", "expert")}}


def balance_stages(costs, stages):
    """Minimize the largest contiguous stage cost with a monotone feasibility search.

    Each layer is indivisible. Reconstruct from the right so equal costs
    have deterministic cut points. This is O(layers log(sum(costs))).
    """
    values = tuple(integer(cost, "layer cost", 0) for cost in bounded(costs, "layer costs", 4096))
    count = integer(stages, "stages", 1, min(len(values), RANK_LIMIT))
    low = max(max(values), (sum(values) + count - 1) // count)
    high = sum(values)
    while low < high:
        pivot = (low + high) // 2
        used, subtotal = 1, 0
        for value in values:
            if subtotal + value > pivot:
                used += 1
                subtotal = 0
            subtotal += value
        if used > count:
            low = pivot + 1
        else:
            high = pivot
    stop = len(values)
    reverse = []
    for remaining in range(count - 1, -1, -1):
        start = stop
        subtotal = 0
        while start > remaining and subtotal + values[start - 1] <= low:
            start -= 1
            subtotal += values[start]
        state(start < stop, "empty stage after balancing")
        reverse.append(Interval(start, stop))
        stop = start
    state(stop == 0, "unassigned layers after balancing")
    return tuple(reversed(reverse))


def explicit_stages(lengths, layers, stages):
    count = integer(stages, "pipeline ranks", 1, RANK_LIMIT)
    values = bounded(lengths, "stage lengths", count, minimum=count)
    start = 0
    plan = []
    for length in values:
        stop = start + integer(length, "stage length", 1, layers)
        plan.append(Interval(start, stop))
        start = stop
    check(start == layers, "stage lengths do not cover exactly the decoder")
    return tuple(plan)


def distribute_experts(loads, ranks):
    """Place expensive experts first under both token and model-count objectives.

    Every owner gets floor(E / R) or ceil(E / R) experts. Greedy placement
    assigns the highest historical load to the least loaded available rank.
    """
    costs = tuple(integer(x, "expert load") for x in bounded(loads, "expert loads", 1 << 20))
    count = integer(ranks, "expert ranks", 1, min(RANK_LIMIT, len(costs)))
    capacity = (len(costs) + count - 1) // count
    quota = len(costs) // count
    owners = [-1] * len(costs)
    used = [0] * count
    current = [0] * count
    extra = len(costs) % count
    for index in sorted(range(len(costs)), key=lambda i: (-costs[i], i)):
        eligible = (r for r in range(count) if used[r] < quota or (extra and used[r] < capacity))
        dest = min(eligible, key=lambda r: (current[r], used[r], r))
        if used[dest] == quota:
            extra -= 1
        owners[index] = dest
        current[dest] += costs[index]
        used[dest] += 1
    state(not extra and max(used) - min(used) <= 1, "unbalanced expert placement")
    return tuple(owners)
