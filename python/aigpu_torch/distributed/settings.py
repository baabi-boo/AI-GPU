# SPDX-License-Identifier: Apache-2.0
"""Per-process collective limits and bounded local diagnostics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import math

import aigpu_ccl as ccl


def check(value, message):
    if not value:
        raise ValueError(message)


def number(value, name, low=0, high=(1 << 63) - 1):
    check(type(value) is int and low <= value <= high, f"{name} must be in [{low}, {high}]")
    return value


def milliseconds(duration):
    check(type(duration) is timedelta and duration > timedelta(),
          "expected a positive datetime.timedelta")
    return number(math.ceil(duration / timedelta(milliseconds=1)), "timeout", 1, 86_400_000)


@dataclass(frozen=True, slots=True)
class Settings:
    """One rank's resource limits. Set a common reduction window on all ranks."""

    timeout: timedelta = timedelta(seconds=30)
    limits: ccl.Limits = ccl.Limits()
    cache_entries: int = 16
    manifest_bytes: int = 64 << 20
    tensor_bytes: int = 256 << 20
    reduction_window: int = 16 << 20
    pending: int = 128
    history: int = 128
    peer_channels: int = 32
    library: str | None = None

    def __post_init__(self):
        milliseconds(self.timeout)
        check(isinstance(self.limits, ccl.Limits), "expected CCL transport limits")
        number(self.cache_entries, "program cache entries", 0, 65536)
        number(self.manifest_bytes, "manifest bytes")
        number(self.tensor_bytes, "tensor bytes", 1)
        number(self.reduction_window, "reduction window", 1024)
        number(self.pending, "pending collective count", 1, 65536)
        number(self.history, "diagnostic history", 0, 65536)
        number(self.peer_channels, "point-to-point channels", 0, 512)


@dataclass(frozen=True, slots=True)
class Trace:
    sequence: int
    operation: str
    elapsed_ns: int
    queue_ns: int
    requested_bytes: int
    published_bytes: int
    traffic_bytes: int
    tensor_rounds: int
    gathered_reductions: int
    success: bool
