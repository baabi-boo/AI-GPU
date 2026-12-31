# SPDX-License-Identifier: Apache-2.0
"""Destination-count negotiation and paired all-to-all schedules."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .._util import integer
from ..managed import Stage
from ..request import Request


def _columns(matrix):
    return tuple(tuple(row) for row in zip(*matrix))


@dataclass(frozen=True, slots=True)
class Traffic:
    """Logical row and byte counts at one rank, including self-directed transfers."""

    outbound: int
    inbound: int
    width: int

    @property
    def queries_sent(self):
        return self.outbound * 8

    @property
    def replies_sent(self):
        return self.inbound * self.width * 4

    @property
    def gradients_sent(self):
        return self.outbound * self.width * 16

    @property
    def queries_received(self):
        return self.inbound * 8

    @property
    def replies_received(self):
        return self.outbound * self.width * 4

    @property
    def gradients_received(self):
        return self.inbound * self.width * 16


@dataclass(frozen=True, slots=True)
class Schedule:
    """One request matrix. Replies transpose it, pullbacks replay it."""

    counts: tuple[tuple[int, ...], ...]
    width: int

    @staticmethod
    def negotiate(tx, outbound, width, limits):
        record = tx.group.session._counts(tx.comm, outbound.counts, tx.call)
        if record.matrix[tx.rank] != outbound.counts:
            raise ValueError("native request count agreement failed")
        tx.stages.append(Stage("row_counts", record.report))
        integer(sum(record.incoming(tx.rank)), "incoming requests", limits.requests)
        return Schedule(record.matrix, width)

    def incoming(self, rank):
        return tuple(row[rank] for row in self.counts)

    def traffic(self, rank):
        index = integer(rank, "rank", len(self.counts) - 1)
        return Traffic(sum(self.counts[index]), sum(self.incoming(index)), self.width)

    def _exchange(self, tx, source, scalar, columns, reverse):
        matrix = _columns(self.counts) if reverse else self.counts
        inputs = sum(matrix[tx.rank])
        outputs = sum(row[tx.rank] for row in matrix)
        if source.shape != (inputs, columns) or source.dtype != np.dtype(scalar):
            raise ValueError("inconsistent embedding send packet")
        request = Request("all_to_all", scalar, (0, columns), lengths=matrix)
        result = tx.execute(request, source)
        if result.shape != (outputs, columns) or result.dtype != np.dtype(scalar):
            raise ValueError("inconsistent embedding receive packet")
        return result

    def queries(self, tx, packets):
        return self._exchange(tx, packets, np.int8, 8, False)

    def replies(self, tx, rows):
        return self._exchange(tx, rows, np.float32, self.width, True)

    def gradients(self, tx, packets):
        return self._exchange(tx, packets, np.int8, self.width * 16, False)
