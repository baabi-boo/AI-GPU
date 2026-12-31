# SPDX-License-Identifier: Apache-2.0
"""Recoverable counts for accumulation, successful updates and discarded windows."""

from __future__ import annotations

from dataclasses import dataclass
import struct

from .._util import integer


_MAX = (1 << 64) - 1
_RECORD = struct.Struct("<4sQQQIII")


@dataclass(frozen=True, slots=True)
class Clock:
    """One attempt consumes one microbatch on every worker."""

    attempts: int
    updates: int
    skipped: int
    pending: int
    growth: int
    scale: int

    @staticmethod
    def initial(policy):
        return Clock(0, 0, 0, 0, 0, policy.initial)

    def _check(self, policy, accumulation):
        for name in ("attempts", "updates", "skipped"):
            integer(getattr(self, name), name, _MAX)
        integer(self.pending, "pending", accumulation - 1)
        integer(self.growth, "growth", policy.interval - 1)
        scale = integer(self.scale, "scale", policy.maximum, policy.minimum)
        if scale & (scale - 1):
            raise ValueError("invalid saved loss scale")
        discarded = self.attempts - self.updates * accumulation - self.pending
        if not self.skipped <= discarded <= self.skipped * accumulation:
            raise ValueError("inconsistent accumulated and discarded microbatch counts")
        if self.growth > self.updates:
            raise ValueError("too many growth steps for the number of updates")
        # A skip discards at most interval-1 growth steps. All
        # remaining successful updates must form complete intervals.
        available = self.updates - self.growth
        interval = policy.interval
        unrecovered = max(0, available - self.skipped * (interval - 1))
        least = (unrecovered + interval - 1) // interval
        most = available // interval
        if least > most:
            raise ValueError("growth counter disagrees with update history")
        # A doubling followed by a halving never gives a larger
        # scale than the opposite order, including at both clamps.
        # The minimum puts all doublings before the skips. The
        # maximum puts them last. Bound shifts even for uint64 counts.
        def grow(current, times):
            return min(policy.maximum, current << min(times, 30))

        def shrink(current):
            return max(policy.minimum, current >> min(self.skipped, 30))

        smallest = shrink(grow(policy.initial, least))
        largest = grow(shrink(policy.initial), most)
        if not smallest <= self.scale <= largest:
            raise ValueError("loss scale cannot be reached in this many attempts")

    def _encode(self):
        return _RECORD.pack(b"OPT1", self.attempts, self.updates, self.skipped,
                            self.pending, self.growth, self.scale)

    @staticmethod
    def _decode(data, policy, accumulation):
        if type(data) is not bytes or len(data) != _RECORD.size:
            raise ValueError("invalid optimizer clock length")
        magic, *values = _RECORD.unpack(data)
        if magic != b"OPT1":
            raise ValueError("unknown optimizer clock")
        clock = Clock(*values)
        clock._check(policy, accumulation)
        return clock

    def _next(self, policy, accumulation, skipped):
        if self.attempts == _MAX:
            raise OverflowError("optimizer attempt counter exhausted")
        step = self.attempts + 1
        if skipped:
            reduced = max(policy.minimum, self.scale // 2)
            return Clock(step, self.updates, self.skipped + 1, 0, 0, reduced)
        if self.pending + 1 < accumulation:
            return Clock(step, self.updates, self.skipped, self.pending + 1, self.growth, self.scale)
        growth = self.growth + 1
        scale = self.scale
        if growth == policy.interval:
            scale = min(policy.maximum, 2 * scale)
            growth = 0
        return Clock(step, self.updates + 1, self.skipped, 0, growth, scale)


@dataclass(frozen=True, slots=True)
class Failure:
    """First numerical issue seen by one worker in a skipped window."""

    rank: int
    parameter: str
    stage: str


@dataclass(frozen=True, slots=True)
class Observation:
    """Numerical choices shared across all workers for one attempted update.

    A norm is present only on a completed reduction window. Rates
    and trust ratios refer to a proposal and may accompany a rejected
    parameter update. An empty failures tuple means no worker vetoed.
    """

    status: str
    before: Clock
    after: Clock
    norm: float | None = None
    clip: float = 1.0
    rates: tuple[tuple[str, float], ...] = ()
    trust: tuple[tuple[str, float], ...] = ()
    failures: tuple[Failure, ...] = ()
