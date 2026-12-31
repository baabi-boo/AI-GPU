# SPDX-License-Identifier: Apache-2.0
"""Sample sparse owner visit counts in bounded global row bins."""

from __future__ import annotations

from dataclasses import dataclass
import struct

import numpy as np

from .. import sparse
from .._util import instance, integer, sequence
from ..group import Group
from ..managed import Budget, Receipt
from ..managed.protocol import Transaction
from ..request import Request
from ..transport import Call
from .cohort import Cohort
from .history import Owners, require_state


_MAX_ROWS = (1 << 31) - 1
_MAX_BINS = 1 << 18
_MAX_VISITS = (1 << 64) - 1
_WIDTH = 12


def _bins(rows, quantum):
    size = integer(rows, "rows", _MAX_ROWS, 1)
    width = integer(quantum, "profile quantum", _MAX_ROWS, 1)
    count = (size + width - 1) // width
    if count > _MAX_BINS:
        raise ValueError("too many profile bins, increase the row quantum")
    return size, width, count


@dataclass(frozen=True, slots=True)
class Profile:
    """Expected accesses per successive group of rows, with a possible short final bin."""

    rows: int
    counts: tuple[int, ...]
    quantum: int = 1

    def __post_init__(self):
        rows, quantum, length = _bins(self.rows, self.quantum)
        raw = sequence(self.counts, "counts", length, length)
        counts = tuple(integer(count, "bin count", min(rows - i * quantum, quantum) * _MAX_VISITS)
                       for i, count in enumerate(raw))
        object.__setattr__(self, "rows", rows)
        object.__setattr__(self, "quantum", quantum)
        object.__setattr__(self, "counts", counts)

    @property
    def edges(self):
        return (*range(0, self.rows, self.quantum), self.rows)

    @property
    def total(self):
        return sum(self.counts)

    def combine(self, other):
        """Combine matching profiles, rejecting sums outside the row counter range."""
        instance(other, Profile, "profile")
        if self.rows != other.rows or self.quantum != other.quantum:
            raise ValueError("profile grids differ")
        counts = tuple(a + b for a, b in zip(self.counts, other.counts))
        return Profile(self.rows, counts, self.quantum)

    def coarsen(self, factor):
        """Compress consecutive bins while preserving all counts and the final boundary."""
        count = integer(factor, "bins per group", _MAX_ROWS // self.quantum, 1)
        merged = tuple(sum(self.counts[i:i + count]) for i in range(0, len(self.counts), count))
        return Profile(self.rows, merged, self.quantum * count)


@dataclass(frozen=True, slots=True)
class Sample:
    """An agreed profile of successful owner visits between two states or since initialization."""

    profile: Profile
    begin: int
    end: int
    previous: bytes | None
    identity: bytes
    receipt: Receipt


def _common(owners, data, kind):
    records = owners._gather(kind, data)
    if any(entry != records[0] for entry in records):
        raise ValueError(f"owner histories disagree on {kind}")
    return records[0]


def _identity(owners, state, kind):
    value = state.identity if state is not None else b""
    first = _common(owners, value[:16], kind)
    second = _common(owners, value[16:], kind)
    if len(first) != 16 or len(second) != 16:
        raise ValueError("invalid sparse state identity")
    return first + second


def _positions(owners, state, prior):
    data = b""
    if state is not None:
        data = struct.pack("<QQ", prior.updates if prior else 0, state.updates)
    record = _common(owners, data, "positions")
    if len(record) != 16:
        raise ValueError("invalid training window")
    begin, end = struct.unpack("<QQ", record)
    if begin > end:
        raise ValueError("visit counts require a nondecreasing optimizer step")
    mode = _common(owners, bytes((prior is not None,)), "baseline mode")
    older = _identity(owners, prior, "baseline") if mode == b"\x01" else None
    current = _identity(owners, state, "current")
    if older is not None and begin == end and older != current:
        raise ValueError("different histories at the same optimizer step")
    return begin, end, older, current


@dataclass(frozen=True, slots=True)
class _Slice:
    first: int
    end: int
    bin: int
    bins: int

    @property
    def length(self):
        return self.end - self.first

    @property
    def bytes(self):
        return self.bins * _WIDTH


def _slices(cohort, size, quantum):
    result = [_Slice(0, 0, 0, 0)] * size
    for rank, worker in enumerate(cohort.workers):
        first, end = cohort.optimizer.table.interval(rank)
        start = first // quantum
        stop = (end + quantum - 1) // quantum if end > first else start
        result[worker] = _Slice(first, end, start, stop - start)
    return result


def _read(state, budget):
    with state._data.capture(limits=budget.image) as image:
        if image is None:
            raise ValueError("missing owner counters")
        budget.tensor.admit(image.schema["visits"])
        return image.read("visits", limits=budget.tensor)


def _counts(state, prior, delta, section, quantum, budget):
    packed = np.empty(section.bytes, np.int8)
    if not section.length:
        return packed
    visits = _read(state, budget)
    if prior is not None:
        baseline = _read(prior, budget)
        if np.any(baseline > visits):
            raise ValueError("a row's visit counter moved backwards")
        np.subtract(visits, baseline, out=visits)
    if np.any(visits > delta):
        raise ValueError("a row's visit count exceeds the update window")
    raw = memoryview(packed).cast("B")
    for index in range(section.bins):
        base = (index + section.bin) * quantum - section.first
        stop = min(base + quantum, section.length)
        # A bin can exceed 64 bits even though every individual
        # counter is valid. Keep the entire 31 + 64 bit sum.
        count = sum(map(int, visits[max(0, base):stop]))
        offset = index * _WIDTH
        raw[offset:offset + _WIDTH] = count.to_bytes(_WIDTH, "little")
    return packed


def _merge(result, sections, rows, quantum, count, delta):
    size = sum(item.bytes for item in sections)
    if type(result) is not np.ndarray or result.dtype != np.int8 or result.shape != (size,):
        raise ValueError("unexpected row profile result")
    raw = memoryview(result).cast("B")
    counts = [0] * count
    offset = 0
    for section in sections:
        for i in range(section.bin, section.bin + section.bins):
            local = int.from_bytes(raw[offset:offset + _WIDTH], "little")
            first = max(section.first, i * quantum)
            end = min(section.end, (i + 1) * quantum)
            if local > (end - first) * delta:
                raise ValueError("owner reports too many visits in a bin")
            counts[i] += local
            offset += _WIDTH
    return Profile(rows, tuple(counts), quantum)


def observe(group, cohort, state, *, prior=None, quantum=1, call=Call(), budget=Budget()):
    """Sample sparse visit histories without sending model or moment tensors to peers.

    All parent workers participate. Supply states only on the active
    cohort. The optional baseline must be from the same placement
    and trajectory. Counts report row updates, not occurrences inside
    an update. The owner at each boundary contributes its partial bin.
    """
    with instance(group, Group, "group")._transaction() as comm:
        tx = Transaction(group, comm, call, budget, group.size)
        instance(cohort, Cohort, "cohort")._check(group.size)
        plan = instance(cohort.optimizer, sparse.Optimizer, "sparse optimizer")
        rows, width, count = _bins(plan.table.rows, quantum)
        tx.agree(b"EOBS", cohort.signature(), struct.pack("<I", width))
        owners = Owners(tx, cohort.workers)
        require_state(plan, owners.rank, state)
        if prior is not None:
            require_state(plan, owners.rank, prior)
        begin, end, older, identity = _positions(owners, state, prior)
        sections = _slices(cohort, group.size, width)
        lengths = tuple(item.bytes for item in sections)
        local = sections[tx.rank]
        budget.admit(24 * local.length + local.bytes + sum(lengths))
        data = _counts(state, prior, end - begin, local, width, budget)
        request = Request("all_gather", np.int8, (sum(lengths),), lengths=lengths)
        raw = tx.execute(request, data)
        profile = _merge(raw, sections, rows, width, count, end - begin)
        tx.barrier("sampled")
        return Sample(profile, begin, end, older, identity, tx.receipt())
