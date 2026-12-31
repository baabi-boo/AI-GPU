# SPDX-License-Identifier: Apache-2.0
"""Straight-line SSA dependencies, topological orders and read-before-write liveness."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..ir import InvalidIR
from ..ir.types import integer


MAX_VALUES = 256
ORDERS = ("source", "depth", "pressure")


@dataclass(frozen=True, slots=True)
class Block:
    """An acyclic, single-result register block with up to two operands per instruction.

    Input numbers are fixed at entry. Operation number i produces value
    arity+i. Inputs can be reloaded at any point from immutable storage.
    Every value must contribute to the final result.
    """

    arity: int
    operands: tuple[tuple[int, ...], ...]

    def __post_init__(self):
        integer(self.arity, "virtual inputs", 1, MAX_VALUES)
        if type(self.operands) not in (list, tuple) or self.arity+len(self.operands) > MAX_VALUES:
            raise InvalidIR("register block exceeds the virtual value bound")
        sources = []
        used = set()
        for k, args in enumerate(self.operands, self.arity):
            if type(args) not in (tuple, list) or not 1 <= len(args) <= 2:
                raise InvalidIR("register block expects unary or binary terms")
            row = tuple(integer(x, "virtual source", 0, k-1) for x in args)
            sources.append(row)
            used.update(row)
        if len(used) != self.result:
            raise InvalidIR("register block contains unused inputs or operations")
        object.__setattr__(self, "operands", tuple(sources))

    @property
    def count(self):
        return self.arity+len(self.operands)

    @property
    def result(self):
        return self.count-1

    @property
    def operations(self):
        return range(self.arity, self.count)

    def args(self, value):
        integer(value, "virtual value", 0, self.result)
        return self.operands[value-self.arity] if value >= self.arity else ()

    @property
    def users(self):
        """One consumer entry per operation, even when an operand appears twice."""
        found = [[] for _ in range(self.count)]
        for dest in self.operations:
            for arg in dict.fromkeys(self.args(dest)):
                found[arg].append(dest)
        return tuple(map(tuple, found))

    @property
    def distances(self):
        height = [0]*self.count
        for dest in reversed(self.operations):
            for arg in self.args(dest):
                height[arg] = max(height[arg], 1+height[dest])
        return tuple(height)

    @property
    def weights(self):
        """Sethi-Ullman numbers, used only as a heuristic on DAGs with shared terms."""
        weights = [1]*self.arity
        for args in self.operands:
            sources = tuple(dict.fromkeys(args))
            first = weights[sources[0]]
            if len(sources) == 1:
                weights.append(first)
            else:
                second = weights[sources[1]]
                weights.append(max(first, second)+int(first == second))
        return tuple(weights)


def _depth(block):
    weights = block.weights
    seen = set()
    ordered = []

    def visit(key):
        if key < block.arity or key in seen:
            return
        seen.add(key)
        # Visit the heavier dependency first without changing source
        # positions in the instruction that consumes the pair.
        for arg in sorted(block.args(key), key=weights.__getitem__, reverse=True):
            visit(arg)
        ordered.append(key)

    visit(block.result)
    return tuple(ordered)


def _pressure(block):
    distances = block.distances
    remaining = list(map(len, block.users))
    ready = set(range(block.arity))
    live = set()
    unissued = set(block.operations)
    result = []
    while unissued:
        choices = []
        for key in unissued:
            args = set(block.args(key))
            if not args <= ready:
                continue
            introduced = len(args-live)
            retired = sum(remaining[arg] == 1 for arg in args)
            peak = introduced+int(not retired)
            choices.append((peak, introduced+1-retired, -distances[key], key))
        if not choices:
            raise InvalidIR("cyclic dependency in register block")
        dest = min(choices)[-1]
        for arg in set(block.args(dest)):
            remaining[arg] -= 1
            if remaining[arg]:
                live.add(arg)
            else:
                live.discard(arg)
        live.add(dest)
        ready.add(dest)
        unissued.remove(dest)
        result.append(dest)
    return tuple(result)


def order(block, strategy):
    if type(block) is not Block or type(strategy) is not str or strategy not in ORDERS:
        raise InvalidIR("expected a register block and an instruction order")
    if strategy == "source":
        return tuple(block.operations)
    if strategy == "depth":
        return _depth(block)
    return _pressure(block)


@dataclass(frozen=True, slots=True)
class Interval:
    value: int
    start: int
    stop: int
    uses: tuple[int, ...]

    def overlaps(self, other):
        """The endpoints are inclusive half steps within the instruction stream."""
        return self.start <= other.stop and other.start <= self.stop


def _intervals(block, sequence):
    if (type(sequence) not in (list, tuple) or len(sequence) != len(block.operands)
            or any(type(x) is not int for x in sequence) or set(block.operations) != set(sequence)):
        raise InvalidIR("instruction order must cover each operation once")
    begin = [None]*block.count
    used = [[] for _ in range(block.count)]
    for i, dest in enumerate((*sequence, None)):
        args = block.args(dest) if dest is not None else (block.result,)
        for src in dict.fromkeys(args):
            if begin[src] is None:
                if src >= block.arity:
                    raise InvalidIR("instruction order violates a dependency")
                begin[src] = 2*i
            used[src].append(i)
        if dest is not None:
            begin[dest] = 2*i+1
    # The extra final read models the store of the returned value.
    return tuple(Interval(v, start, 2*used[v][-1], tuple(used[v])) for v, start in enumerate(begin))


def _conflicts(lifetimes):
    neighbors = [[] for _ in lifetimes]
    for i, a in enumerate(lifetimes):
        for b in lifetimes[:i]:
            if a.overlaps(b):
                neighbors[a.value].append(b.value)
                neighbors[b.value].append(a.value)
    return tuple(map(tuple, neighbors))


def _pressure_curve(lifetimes, n):
    changes = [0]*(2*n+2)
    for interval in lifetimes:
        changes[interval.start] += 1
        changes[interval.stop+1] -= 1
    running = 0
    for i in range(len(changes)-1):
        running += changes[i]
        yield running


@dataclass(frozen=True, slots=True)
class Liveness:
    """All physical interference constraints for one particular instruction order."""

    block: Block
    sequence: tuple[int, ...]
    intervals: tuple[Interval, ...] = field(init=False)
    conflicts: tuple[tuple[int, ...], ...] = field(init=False, repr=False)
    pressure: tuple[int, ...] = field(init=False)

    def __post_init__(self):
        if type(self.block) is not Block:
            raise InvalidIR("expected a virtual register block")
        spans = _intervals(self.block, self.sequence)
        object.__setattr__(self, "sequence", tuple(self.sequence))
        object.__setattr__(self, "intervals", spans)
        object.__setattr__(self, "conflicts", _conflicts(spans))
        object.__setattr__(self, "pressure", tuple(_pressure_curve(spans, len(self.sequence))))

    @classmethod
    def analyze(cls, block, strategy="source"):
        return cls(block, order(block, strategy))

    @property
    def peak(self):
        return max(self.pressure)

    @property
    def edges(self):
        return tuple((i, j) for i, row in enumerate(self.conflicts) for j in row if i < j)

    def describe(self):
        return {
            "order": self.sequence, "peak": self.peak, "pressure": self.pressure,
            "intervals": [asdict(interval) for interval in self.intervals],
            "edges": self.edges,
        }
