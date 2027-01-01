# SPDX-License-Identifier: Apache-2.0
"""Route result impressions to unique catalog owners for exact coverage and concentration."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from .._util import integer
from ..managed import Stage
from ..request import Request


_FIELDS = ("positions", "unique", "maximum", "squared", "log_sum")
SUMMARY = len(_FIELDS)
WIDTH = SUMMARY + 2
_ROW_BYTES = 16

# At most 2**34 positions and 2**22 hits per row. Squared counts
# sum to at most 2**56. Each nonzero binary64 n log n is at least
# one, hence an integer in units of 2**-52. The sum in those units
# is below 2**90 since log(2**22) < 16. Two 46-bit limbs suffice
# for either statistic, even after gathering every catalog owner.
_LIMB_BITS = 46
_BASE = 1 << _LIMB_BITS


def _accumulate(row, index, units):
    """Accumulate an unsigned moment in a pair of exactly representable limbs."""
    combined = int(row[index]) + units
    row[index] = combined & (_BASE - 1)
    row[index + 1] += combined >> _LIMB_BITS


def validate_limbs(values):
    if np.any(values != np.floor(values)) or np.any(values >= _BASE):
        raise ValueError("invalid exposure moment limbs")


def summarize(values):
    """Recombine separately summed limbs after the rank-order reduction.

    At most 128 owners contribute to each limb, so every partial
    and the complete limb sum fit within binary64's 53 bits.
    """
    for row in values.reshape(-1, WIDTH):
        squared = int(row[3]) + (int(row[4]) << _LIMB_BITS)
        units = int(row[5]) + (int(row[6]) << _LIMB_BITS)
        row[3] = float(squared)
        row[4] = math.ldexp(float(units), -52)


@dataclass(frozen=True, slots=True)
class Traffic:
    """Logical exposure records and positions before and after source coalescing."""

    selected: int
    sent: int
    received: int
    accumulated: int

    @property
    def sent_bytes(self):
        return _ROW_BYTES * self.sent

    @property
    def received_bytes(self):
        return _ROW_BYTES * self.received


def _records(dataset, window, matches, policy):
    """Pack sorted, coalesced (row, cohort, first included cutoff, frequency) records."""
    selected = matches.ids[:, :policy.depth]
    queries, positions = np.nonzero(selected >= 0)
    if not positions.size:
        return np.empty((0, 4), dtype="<u4"), 0
    rows = selected[queries, positions].astype("<u8")
    buckets = np.searchsorted(policy.cutoffs, positions + 1).astype("<u8")
    groups = dataset.truth.cohorts
    if groups is None:
        segments = np.zeros(positions.size, dtype="<u8")
    else:
        segments = groups[window.local][queries].astype("<u8") + np.uint64(1)
    # Each segment and bucket fits eight bits under Policy's limits.
    combined = (rows << 16) | (segments << 8) | buckets
    unique, counts = np.unique(combined, return_counts=True)
    packet = np.empty((len(unique), 4), dtype="<u4")
    packet[:, 0] = unique >> 16
    packet[:, 1] = (unique >> 8) & 255
    packet[:, 2] = unique & 255
    packet[:, 3] = counts
    return packet, len(positions)


def _partition(table, records):
    destinations = table._destinations(records[:, 0])
    counts = np.bincount(destinations, minlength=table.size)
    order = np.argsort(destinations, kind="stable")
    return records[order].view(np.int8), tuple(map(int, counts))


def _exchange(tx, index, window, policy, records):
    source, counts = _partition(index.table, records)
    negotiated = tx.group.session._counts(tx.comm, counts, tx.call)
    tx.stages.append(Stage("exposure_counts", negotiated.report))
    if negotiated.matrix[tx.rank] != counts:
        raise ValueError("owner exposure counts differ from local agreement")
    for row, queries in zip(negotiated.matrix, window.counts):
        if sum(row) > queries * policy.depth:
            raise ValueError("exposure count exceeds the number of ranked positions")
    incoming = negotiated.incoming(tx.rank)
    if not any(sum(row) for row in negotiated.matrix):
        return np.empty((0, 4), dtype="<u4"), incoming
    request = Request("all_to_all", np.int8, (0, _ROW_BYTES), lengths=negotiated.matrix)
    data = tx.execute(request, source)
    if data.dtype != np.int8 or data.shape != (sum(incoming), _ROW_BYTES):
        raise ValueError("invalid exposure packet")
    return data.view("<u4"), incoming


class Catalog:
    """Sparse owner-local histogram by cohort, row and first applicable cutoff.

    A row can occur at most once per query. The non-cumulative
    histogram lets the wire carry each position only once, regardless
    of how many requested cutoffs include it.
    """

    def __init__(self, index, policy, rank, resources):
        self.index = index
        self.policy = policy
        self.first, self.end = index.table.interval(rank)
        self.width = len(policy.cutoffs)
        self.maximum = resources.ownership
        self.entries = {}

    def _add(self, group, row, bucket, frequency):
        key = group, row
        bins = self.entries.get(key)
        if bins is None:
            integer(len(self.entries) + 1, "exposure ownership entries", self.maximum)
            bins = [0] * self.width
            self.entries[key] = bins
        bins[bucket] += frequency

    def receive(self, records, sizes, window):
        start = 0
        accumulated = 0
        for length, queries in zip(sizes, window.counts):
            stop = start + length
            previous = None
            item_total = 0
            position_total = [0] * self.width
            for entry in records[start:stop]:
                row, group, bucket, count = map(int, entry)
                if not self.first <= row < self.end or row == self.index.padding:
                    raise ValueError("exposure outside the owning shard")
                if not 0 <= bucket < self.width:
                    raise ValueError("exposure outside cutoff list")
                if self.policy.cohorts:
                    if not 1 <= group <= len(self.policy.cohorts):
                        raise ValueError("exposure outside cohort list")
                elif group:
                    raise ValueError("unexpected cohort-specific exposure")
                key = row, group, bucket
                if previous is not None and previous >= key:
                    raise ValueError("exposure records must be sorted and coalesced per source")
                if previous is None or previous[0] != row:
                    item_total = 0
                previous = key
                item_total += count
                if count <= 0 or item_total > queries:
                    raise ValueError("one catalog item cannot appear twice in a query")
                self._add(0, row, bucket, count)
                if group:
                    self._add(group, row, bucket, count)
                position_total[bucket] += count
                accumulated += count
            for i, total in enumerate(position_total):
                lo = self.policy.cutoffs[i - 1] if i else 0
                if total > queries * (self.policy.cutoffs[i] - lo):
                    raise ValueError("exposure bucket exceeds its position capacity")
            start = stop
        if start != len(records):
            raise ValueError("unexpected trailing exposure records")
        return accumulated

    def charge(self, window):
        """Logical staging for source packing, the largest possible arrival and counters."""
        local = window.stop - window.start
        width = self.policy.depth
        receive = window.size * min(width, self.end - self.first)
        amount = min(self.maximum, len(self.entries) + receive * (2 if self.policy.cohorts else 1))
        return (192 * local * width + 32 * receive + self._storage(amount))

    def _storage(self, count):
        return count * (160 + 40 * self.width)

    @property
    def retained(self):
        return self._storage(len(self.entries))

    def deliver(self, tx, dataset, window, matches):
        records, count = _records(dataset, window, matches, self.policy)
        received, sizes = _exchange(tx, self.index, window, self.policy, records)
        exposed = self.receive(received, sizes, window)
        return Traffic(count, len(records), len(received), exposed)

    def result(self):
        """Expose exact counts and local sufficient statistics for entropy and concentration."""
        shape = (len(self.policy.labels), self.width)
        values = np.zeros((*shape, WIDTH), dtype="f8")
        for (group, _row), bins in self.entries.items():
            count = 0
            for i, part in enumerate(bins):
                count += part
                if not count:
                    continue
                row = values[group, i]
                row[0] += count
                row[1] += 1
                row[2] = max(row[2], count)
                _accumulate(row, 3, count * count)
                _accumulate(row, 5, int(math.ldexp(count * math.log(count), 52)))
        return values
