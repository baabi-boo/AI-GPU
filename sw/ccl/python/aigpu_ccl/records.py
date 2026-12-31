# SPDX-License-Identifier: Apache-2.0
"""Value snapshots of topology costs, layouts and execution counters."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import _abi
from ._util import ALGORITHMS, OPERATIONS, OVERFLOWS, REDUCTIONS, TYPES


@dataclass(frozen=True, slots=True)
class Estimate:
    rounds: int
    transfers: int
    segments: int
    workspace_bytes: int
    largest_workspace_bytes: int
    payload_bytes: int
    routed_bytes: int
    estimated_ns: int

    @classmethod
    def _from(cls, value):
        return cls(value.rounds, value.transfers, value.segments, value.workspace_bytes,
                   value.largest_workspace_bytes, value.payload_bytes, value.routed_bytes,
                   value.estimated_ns)


@dataclass(frozen=True, slots=True)
class PlanInfo:
    ranks: int
    candidates: int
    algorithm: str
    operation: str
    scalar: str
    reduction: str
    overflow: str
    links: int
    estimate: Estimate

    @classmethod
    def _from(cls, value):
        return cls(value.ranks, value.candidates, ALGORITHMS[value.algorithm],
                   OPERATIONS[value.operation], TYPES[value.type], REDUCTIONS[value.reduction],
                   OVERFLOWS[value.overflow], value.links, Estimate._from(value.estimate))


@dataclass(frozen=True, slots=True)
class TensorInfo:
    """A missing shape denotes an unused rank operand. Empty shards have a shape."""
    shape: tuple[int, ...] | None
    contiguous: bool
    bytes: int
    row_stride: int
    regions: int

    @classmethod
    def _from(cls, value):
        shape = tuple(value.shape[:value.dimensions]) if value.dimensions else None
        return cls(shape, bool(value.contiguous), value.bytes, value.row_stride, value.regions)

    def allocate(self, dtype):
        if self.shape is None:
            return None
        result = np.empty(self.shape, dtype=dtype)
        if result.nbytes != self.bytes:
            raise ValueError("allocation does not match compiled layout")
        return result


@dataclass(frozen=True, slots=True)
class RankInfo:
    input: TensorInfo
    output: TensorInfo
    workspace_bytes: int
    sends: int
    receives: int
    combines: int
    sent_bytes: int
    received_bytes: int

    @classmethod
    def _from(cls, value):
        return cls(TensorInfo._from(value.input), TensorInfo._from(value.output),
                   value.workspace_bytes, value.sends, value.receives, value.combines,
                   value.sent_bytes, value.received_bytes)


@dataclass(frozen=True, slots=True)
class Candidate:
    algorithm: str
    estimate: Estimate | None
    rejection: str | None

    @classmethod
    def _from(cls, value):
        estimate = Estimate._from(value.estimate) if value.feasible else None
        rejection = None if value.feasible else value.rejection.decode(errors="replace")
        return cls(ALGORITHMS[value.algorithm], estimate, rejection)


@dataclass(frozen=True, slots=True)
class LinkStats:
    transfers: int
    bytes: int
    busy_ns: int


@dataclass(frozen=True, slots=True)
class Route:
    latency_ns: int
    estimated_ns: int
    bottleneck_bytes_per_us: int
    links: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Round:
    first: int
    count: int
    payload_bytes: int
    estimated_ns: int


@dataclass(frozen=True, slots=True)
class Segment:
    """Source or destination None denotes all ranks. Offsets are packed bytes."""
    source: int | None
    destination: int | None
    input_offset: int
    output_offset: int
    elements: int
    block: int
    stripe: int
    wire_bytes: int

    @classmethod
    def _from(cls, value):
        source = None if value.source == _abi.EVERY_RANK else value.source
        destination = None if value.destination == _abi.EVERY_RANK else value.destination
        return cls(source, destination, value.input_offset, value.output_offset, value.elements,
                   value.block, value.stripe, value.wire_bytes)


@dataclass(frozen=True, slots=True)
class Transfer:
    round: int
    segment: int
    source: int
    destination: int
    action: str


@dataclass(frozen=True, slots=True)
class Statistics:
    transfers: int
    combined_elements: int
    saturated_elements: int
    payload_bytes: int


@dataclass(frozen=True, slots=True)
class Execution:
    """Rank-indexed outputs and aggregate endpoint statistics."""
    outputs: list[np.ndarray | None]
    stats: Statistics


@dataclass(frozen=True, slots=True)
class Step:
    direction: str
    peer: int | None
    event: int | None
    bytes: int

    @classmethod
    def _from(cls, value):
        if value.direction == 0:
            return cls("finish", None, None, value.bytes)
        return cls(("finish", "send", "receive")[value.direction], value.peer, value.event,
                   value.bytes)


@dataclass(frozen=True, slots=True)
class LocalResult:
    output: np.ndarray | None
    saturated_elements: int
