# SPDX-License-Identifier: Apache-2.0
"""Local embedding capacity checks and observed routing cardinalities."""

from __future__ import annotations

from dataclasses import dataclass

from .transport import Traffic


@dataclass(frozen=True, slots=True)
class Work:
    """Local source and owner activity, with separate forward and transpose admission charges."""

    tokens: int
    padding: int
    output_rows: int
    distinct: int
    owner_rows: int
    owner_occurrences: int
    owner_runs: int
    logical_reads: int
    forward_bytes: int
    backward_bytes: int
    traffic: Traffic

    @property
    def duplicate_tokens(self):
        return self.tokens - self.padding - self.distinct

    @property
    def shared_queries(self):
        """Requests avoided by combining the same ID from multiple sources at this owner."""
        return self.traffic.inbound - self.owner_rows


def forward(shape, traffic):
    """Charge dense rows only after the compact destination matrix is known."""
    # Source: routing, replies, optional saved replies, pooled outputs,
    # FP64 accumulators, winner coordinates and weighted row scratch.
    # Owner: query IDs and sorting, unique rows, and dense replies.
    replies = traffic.replies_received + traffic.replies_sent
    query = 96 * traffic.inbound + traffic.queries_sent
    rows = shape.width * shape.rows * 40
    temporary = 80 * shape.width if shape.tokens or traffic.inbound else 0
    return shape.routing_bytes + query + 4 * replies + rows + temporary


def backward(shape, traffic, received):
    # Source: saved maps, optional samples and winner table, source
    # partials and sample adjoints. Owner: inbound partials, totals
    # and final immutable sparse gradient.
    inputs = shape.routing_bytes + 8 * shape.tokens
    tape = 12 * shape.width * shape.rows + traffic.replies_received
    wire = traffic.gradients_sent + traffic.gradients_received
    owner = 64 * traffic.inbound + 48 * received * shape.width
    temporary = 96 * shape.width if shape.tokens or traffic.inbound else 0
    return inputs + tape + wire + owner + temporary


def measure(table, batch, requests, owner, traffic):
    shape = batch.shape
    count = int(owner.identifiers.size)
    return Work(shape.tokens, shape.tokens - batch.active.size, shape.rows, requests.identifiers.size,
                count, int(owner.frequencies.sum(dtype="u8")), owner.runs,
                count * table.width * table.scalar.width, forward(shape, traffic),
                backward(shape, traffic, count), traffic)
