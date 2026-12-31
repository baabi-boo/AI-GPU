# SPDX-License-Identifier: Apache-2.0
"""Limits and telemetry for one host process in a private local rank group."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass

import numpy as np

from . import _abi
from . import _transport as abi
from ._util import integer
from .records import Statistics


@dataclass(frozen=True, slots=True)
class Limits:
    """Positive frame budgets. Metadata directory bytes include record headers."""
    packet_bytes: int = 16 << 20
    agreement_bytes: int = 16 << 20
    metadata_bytes: int = 64 << 10
    gathered_bytes: int = 4 << 20

    def __post_init__(self):
        largest = min(_abi.EVERY_RANK, _abi.MAX_SIZE >> 1)
        for name in ("packet_bytes", "agreement_bytes", "metadata_bytes", "gathered_bytes"):
            object.__setattr__(self, name, integer(getattr(self, name), name, largest, 1))

    def _native(self):
        return abi.Limits(ct.sizeof(abi.Limits), self.packet_bytes, self.agreement_bytes,
                          self.metadata_bytes, self.gathered_bytes)

    @classmethod
    def _from(cls, item):
        return cls(item.packet_bytes, item.agreement_bytes, item.metadata_bytes,
                   item.gathered_bytes)

    @classmethod
    def defaults(cls, *, library=None):
        api = abi.library(library)
        return cls._from(api.query(abi.Limits, api.DefaultLimits))


@dataclass(frozen=True, slots=True)
class Call:
    """Agree on the same numeric tag on every rank. Timeout is local."""
    tag: int = 0
    timeout_ms: int = 30000

    def __post_init__(self):
        object.__setattr__(self, "tag", integer(self.tag, "tag", abi.MAX_U64))
        timeout = integer(self.timeout_ms, "timeout_ms", abi.MAX_TIMEOUT, 1)
        object.__setattr__(self, "timeout_ms", timeout)

    def _native(self):
        return abi.Call(self.tag, self.timeout_ms)

    @classmethod
    def defaults(cls, *, library=None):
        api = abi.library(library)
        item = api.query(abi.Call, api.DefaultCall)
        return cls(item.tag, item.timeout_ms)


@dataclass(frozen=True, slots=True)
class Progress:
    completed: int
    active: bool
    aborted: bool


@dataclass(frozen=True, slots=True)
class Traffic:
    """Observed local socket traffic. Payload bytes exclude protocol metadata."""
    sent_frames: int
    received_frames: int
    sent_bytes: int
    received_bytes: int
    sent_payload: int
    received_payload: int
    send_waits: int
    receive_waits: int

    @classmethod
    def _from(cls, value):
        return cls(value.sent_frames, value.received_frames, value.sent_bytes,
                   value.received_bytes, value.sent_payload, value.received_payload,
                   value.send_waits, value.receive_waits)


@dataclass(frozen=True, slots=True)
class Report:
    epoch: int
    sequence: int
    tag: int
    elapsed_ns: int
    traffic: Traffic

    @classmethod
    def _from(cls, record):
        return cls(record.epoch, record.sequence, record.tag, record.elapsed_ns,
                   Traffic._from(record.traffic))


@dataclass(frozen=True, slots=True)
class Metadata:
    records: tuple[bytes, ...]
    report: Report


@dataclass(frozen=True, slots=True)
class Partitions:
    lengths: tuple[int, ...]
    report: Report


@dataclass(frozen=True, slots=True)
class Counts:
    """Size of every source to destination exchange in axis units."""
    matrix: tuple[tuple[int, ...], ...]
    report: Report

    def incoming(self, destination):
        rank = integer(destination, "destination", len(self.matrix) - 1)
        return tuple(row[rank] for row in self.matrix)


@dataclass(frozen=True, slots=True)
class Outcome:
    """One local output and the statistics agreed upon by all members."""
    output: np.ndarray | None
    local_saturated: int
    totals: Statistics
    report: Report

    @classmethod
    def _from(cls, record, output):
        stats = record.totals
        totals = Statistics(stats.transfers, stats.combined_elements,
                            stats.saturated_elements, stats.payload_bytes)
        return cls(output, record.local_saturated, totals, Report._from(record.report))
