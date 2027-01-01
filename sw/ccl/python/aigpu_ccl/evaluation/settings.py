# SPDX-License-Identifier: Apache-2.0
"""Deterministic ranking policy and bounded evaluation schedules."""

from __future__ import annotations

from dataclasses import dataclass
import json
import struct

from .._util import choice, instance, integer, sequence
from ..retrieval import Index, Limits


def _names(values):
    names = sequence(values, "cohort names", 16)
    for name in names:
        if type(name) is not str or not name.isascii() or not name.isprintable():
            raise ValueError("cohort names must be printable ASCII")
        if not 1 <= len(name) <= 64 or name.strip() != name or name == "all":
            raise ValueError("use a short, nonempty, nonreserved cohort name")
    if len(set(names)) != len(names):
        raise ValueError("cohort names must be distinct")
    return names


def _cutoffs(values, maximum):
    items = sequence(values, "rank cutoffs", 32, 1)
    ordered = tuple(integer(k, "cutoff", maximum, 1) for k in items)
    if ordered != tuple(sorted(set(ordered))):
        raise ValueError("cutoffs must be strictly increasing")
    return ordered


@dataclass(frozen=True, slots=True)
class Policy:
    """Scoring policy common to every worker in an evaluation.

    Cohort IDs address the user-supplied names, starting at zero.
    The aggregate over all cohorts is always included separately.
    """

    cutoffs: tuple[int, ...]
    cohorts: tuple[str, ...] = ()
    gain: str = "linear"
    empty: str = "skip"
    filtered: str = "error"

    def __post_init__(self):
        object.__setattr__(self, "cutoffs", _cutoffs(self.cutoffs, 65536))
        object.__setattr__(self, "cohorts", _names(self.cohorts))
        for name, options in (("gain", ("linear", "exponential")),
                              ("empty", ("zero", "skip", "error")),
                              ("filtered", ("drop", "retain", "error"))):
            value = getattr(self, name)
            if type(value) is not str:
                raise TypeError(f"{name} must be a string")
            choice(value, options, name)

    @property
    def labels(self):
        return ("all", *self.cohorts)

    @property
    def depth(self):
        return self.cutoffs[-1]

    def encode(self):
        data = {name: getattr(self, name) for name in self.__slots__}
        return json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii")

    def check(self, index):
        if self.depth > instance(index, Index, "retrieval index").k:
            raise ValueError("cutoff exceeds the retrieval depth")


@dataclass(frozen=True, slots=True)
class Resources:
    """Admission for one complete dataset in addition to per-batch retrieval limits."""

    queries: int = 1 << 20
    judgments: int = 1 << 22
    exclusions: int = 1 << 22
    positions: int = 1 << 24
    products: int = 1 << 32
    rounds: int = 8192
    ownership: int = 1 << 20
    batch: Limits = Limits()

    def __post_init__(self):
        instance(self.batch, Limits, "batch retrieval limits")
        for name, hard in (("queries", 1 << 22), ("judgments", 1 << 27),
                           ("exclusions", 1 << 27), ("positions", 1 << 34),
                           ("products", 1 << 48), ("rounds", 65536), ("ownership", 1 << 24)):
            value = integer(getattr(self, name), name, hard, 1)
            object.__setattr__(self, name, value)


@dataclass(frozen=True, slots=True)
class Window:
    """A deterministic subdivision of the global dataset retaining each local query order."""

    ordinal: int
    start: int
    stop: int
    counts: tuple[int, ...]

    @property
    def local(self):
        return slice(self.start, self.stop)

    @property
    def size(self):
        return sum(self.counts)


def _prefix(counts, rank_limit):
    """Count queries from each rank in the first rank_limit entries of the round robin.

    At level L each rank has supplied min(count, L) queries. Binary
    search locates the last complete level, then earlier nonempty
    ranks supply any remaining entries of the next level.
    """
    low = 0
    high = max(counts) + 1
    while high - low > 1:
        middle = (low + high) // 2
        if sum(min(n, middle) for n in counts) <= rank_limit:
            low = middle
        else:
            high = middle
    result = [min(n, low) for n in counts]
    pending = rank_limit - sum(result)
    for i, n in enumerate(counts):
        if not pending:
            break
        if n > low:
            result[i] += 1
            pending -= 1
    return tuple(result)


@dataclass(frozen=True, slots=True)
class Schedule:
    """A fair sequence of query batches with no padding or missing local examples."""

    counts: tuple[int, ...]
    capacity: int

    def __post_init__(self):
        values = sequence(self.counts, "query counts", minimum=1)
        counts = tuple(integer(n, "query count", 1 << 22) for n in values)
        integer(sum(counts), "global queries", 1 << 22)
        object.__setattr__(self, "counts", counts)
        object.__setattr__(self, "capacity", integer(self.capacity, "batch capacity", 1 << 22, 1))

    @property
    def total(self):
        return sum(self.counts)

    @property
    def rounds(self):
        return (self.total + self.capacity - 1) // self.capacity

    def windows(self, rank):
        owner = integer(rank, "rank", len(self.counts) - 1)
        start = (0,) * len(self.counts)
        for ordinal in range(self.rounds):
            stop = _prefix(self.counts, min(self.total, (ordinal + 1) * self.capacity))
            sizes = tuple(b - a for a, b in zip(start, stop))
            yield Window(ordinal, start[owner], stop[owner], sizes)
            start = stop

    @classmethod
    def agree(cls, tx, index, policy, dataset, capacity, resources):
        values = (dataset.size, dataset.entries, dataset.exclusions)
        # Version two uses two limbs per exposure moment in the final gather.
        packet = struct.pack("<4sIII", b"EVC2", *values)
        received = tx._gather("dataset", packet)
        if any(len(item) != 16 or item[:4] != b"EVC2" for item in received):
            raise ValueError("invalid retrieval dataset record")
        if received[tx.rank] != packet:
            raise ValueError("local retrieval dataset record changed")
        sizes = [struct.unpack_from("<III", record, 4) for record in received]
        counts = tuple(n for n, _, _ in sizes)
        plan = cls(counts, capacity)
        integer(plan.total, "global query count", resources.queries)
        integer(sum(j for _, j, _ in sizes), "global judgments", resources.judgments)
        integer(sum(e for _, _, e in sizes), "global exclusions", resources.exclusions)
        integer(plan.rounds, "batch count", resources.rounds)
        integer(plan.total * policy.depth, "global result positions", resources.positions)
        first, end = index.table.interval(tx.rank)
        integer((end - first) * plan.total * index.table.width, "owner products",
                resources.products)
        return plan
