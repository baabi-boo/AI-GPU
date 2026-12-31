# SPDX-License-Identifier: Apache-2.0
"""Recover intervals between observed DXA boundaries without assuming a clock rate."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, Protocol

from sw.tools.dxa_int8_gemm.dxa_gemm.monitor import fragments, number

from .profile import Interval, Timeline
from .records import ProfileError, check, same, uint


class ScheduledPair(Protocol):
    @property
    def cycles(self) -> int: ...

    @property
    def events(self) -> dict[str, dict]: ...

    @property
    def failed(self) -> bool: ...

    @property
    def second_size(self) -> int: ...


def _edges(record: dict, width: int, count: int) -> Iterator[tuple[int, ...]]:
    same(record["count"], count, "native edge count")
    value = record["trace"]
    check(type(value) is str and len(value) <= width * count * 21, "invalid native trace")
    rows = value.split(",")
    check(len(rows) == count, "trace edge count mismatch")
    previous = (0, 0)
    for row in rows:
        parts = row.split(":")
        check(len(parts) == width, "malformed trace edge")
        fields = tuple(number(s) for s in parts)
        check(fields[:2] > previous and fields[0] > 0, "repeated or unordered edge")
        check(fields[1] <= 1 and fields[2] <= 1, "invalid lane or response")
        previous = fields[:2]
        yield fields


def _allocator(text: str, retire: bool, low: int, high: int) -> Iterator[Interval]:
    check(type(text) is str and len(text) <= 512, "malformed allocator trace")
    rows = [row.split(":") for row in text.split(",")]
    check(len(rows) == 4 and all(len(row) == 7 for row in rows), "incomplete allocator trace")
    begin, end, query, response = (number(row[0]) for row in rows)
    check(low < begin < end < query < response < high, "allocator edges outside their command")
    check([row[1] for row in rows] == ["1", "0", "1", "0"], "allocator direction")
    same(rows[0][2], "1" if retire else "0", "allocator operation")
    same(rows[2][2], "2", "allocator query")
    operation = "Deallocate" if retire else "Allocate"
    state = "empty" if retire else "live"
    yield Interval("TMEM allocator", "allocator", operation, begin, end)
    yield Interval("TMEM allocator", "allocator", f"Query {state}", query, response)


def _configuration(launch: ScheduledPair) -> Iterator[Interval]:
    source = launch.events["SECOND_SOURCE"]
    revoked = source["raw_revoked"] == 3
    table = launch.events["SECOND_SOURCE_CFG"]
    pending = {}
    for row in _edges(table, 11, 8 if revoked else 4):
        clock, lane, response, tag, status, enabled, read, write, base, end, _ = row
        if not response:
            check(lane not in pending, "overlapping source permission commands")
            check((enabled, read, write, base, end) in ((1, 1, 0, 576, 768), (0, 0, 0, 0, 0)),
                  "unexpected source permission")
            pending[lane] = (clock, tag, enabled)
            continue
        check(lane in pending, "unmatched source permission response")
        accepted, expected_tag, install = pending.pop(lane)
        check(accepted < clock and tag == expected_tag and status == 1 - install,
              "invalid source permission response")
        if install:
            lo, hi = source["install_cmd"], source["install_paid"]
        elif not launch.failed:
            lo, hi = source["close_cmd"], source["close_paid"]
        else:
            error = launch.events["SECOND_SOURCE_ERROR_REVOKE"]
            lo, hi = error["cmd_cycle"], error["paid_cycle"]
        check(lo < accepted < clock < hi, "source permission outside its command")
        yield Interval(f"Permission {lane}", "permission", "Install" if install else "Revoke",
                       accepted, clock, {"tag": tag})
    check(not pending, "outstanding source permission command")


@dataclass(frozen=True)
class Read:
    ordinal: int
    lane: int
    tag: int
    beat: int
    start: int
    end: int
    width: int

    def interval(self) -> Interval:
        return Interval(f"Source guard {self.lane}", "guard", f"Read beat {self.beat}",
                        self.start, self.end, {"ordinal": self.ordinal, "tag": self.tag,
                                              "beat": self.beat, "bytes": self.width})


def _guard(launch: ScheduledPair) -> list[Read]:
    size = launch.second_size
    trace = launch.events["SECOND_SOURCE_GUARD"]
    consume = launch.events["SECOND_SOURCE"]["consume"]
    last = launch.events["SECOND_SOURCE_FEED"]["last_cycle"]
    beats = fragments(0x240, size)
    reads = []
    pending = {}
    seen = set()
    issued = 0
    remaining = size
    for clock, lane, response, tag, beat in _edges(trace, 5, 2 * len(beats)):
        check(consume < clock <= last, "read outside source feed")
        if not response:
            check(issued < len(beats) and lane == issued % 2 and beats[issued] == beat,
                  "wrong read sequence")
            check(lane not in pending and tag not in seen and 128 <= tag < 256 and tag % 2 == lane,
                  "overlapping or invalid read identity")
            width = 1 << min(3, remaining.bit_length() - 1)
            pending[lane] = (issued, tag, beat, clock, width)
            seen.add(tag)
            issued += 1
            remaining -= width
            continue
        check(lane in pending and beat == 0, "unmatched read response")
        ordinal, wanted, address, begin, width = pending.pop(lane)
        check(wanted == tag and begin < clock, "invalid read response")
        reads.append(Read(ordinal, lane, tag, address, begin, clock, width))
    check(not pending and not remaining, "incomplete source feed")
    return sorted(reads, key=lambda read: read.ordinal)


def _serialization(reads: list[Read], last: int) -> Iterator[Interval]:
    """A later issue fixes an earlier load. Never draw the last two as exact loads."""
    end = 0
    for i, read in enumerate(reads):
        ready = max(end, read.end + 2)
        if i + 2 < len(reads):
            start = reads[i + 2].start - 3
            check(start >= ready, "negative source serializer wait")
            yield Interval("Reconstructed loads", "serializer", f"Fragment {i}", start,
                           start + read.width, {"bytes": read.width, "ordinal": i,
                                               "inferred_from_reissue": True})
        else:
            start = ready
            yield Interval("Load bounds", "bound", f"Fragment {i} earliest load", start,
                           start, {"bytes": read.width, "ordinal": i})
        end = start + read.width
    check(end <= last, "source drained before the last fragment could be served")


class _Phases:
    def __init__(self, cycles: int):
        self.cycles = cycles
        self.boundary = 0
        self.events = []

    def until(self, end: int, label: str, category: str) -> None:
        uint(end, label, maximum=self.cycles)
        check(end > self.boundary, f"out-of-order milestone {label}")
        self.events.append(Interval("Pair phases", category, label, self.boundary, end))
        self.boundary = end

    def finish(self, name: str) -> None:
        if self.boundary < self.cycles:
            self.until(self.cycles, name, "unresolved")

    def marker(self, clock: int, name: str, category: str) -> None:
        self.events.append(Interval("Receipts", category, name, clock, clock))

    def source(self, launch: ScheduledPair) -> None:
        source = launch.events["SECOND_SOURCE"]
        feed = launch.events["SECOND_SOURCE_FEED"]
        self.until(source["install_cmd"], "Prepare source", "setup")
        self.until(source["install_paid"], "Install source", "permission")
        self.until(source["consume"], "Source admission", "setup")
        self.until(feed["last_cycle"], "Source feed", "source")
        self.until(feed["terminal_cycle"], "Finish source", "source")
        self.until(source["handoff"], "Import handoff", "source")
        self.events.extend(_configuration(launch))
        reads = _guard(launch)
        self.events.extend(read.interval() for read in reads)
        self.events.extend(_serialization(reads, feed["last_cycle"]))

    def failure(self, launch: ScheduledPair) -> None:
        failure = launch.events.get("SECOND_READ_FAILURE")
        revoke = launch.events.get("SECOND_SOURCE_ERROR_REVOKE")
        if failure:
            self.until(failure["verify_cycle"], "Work through failed read", "failure")
            self.marker(self.boundary, "Read status 5", "failure")
            self.until(failure["offer_cycle"], "Offer failure", "failure")
            self.until(failure["paid_cycle"], "Report held", "failure")
            self.until(self.boundary + uint(failure["quiet_tail_samples"], "failure observation"),
                       "Observe quarantine", "quiet")
            if revoke:
                self.until(revoke["cmd_cycle"], "Revoke admission", "permission")
                self.until(revoke["offer_cycle"], "Disable sources", "permission")
                self.until(revoke["paid_cycle"], "Revoke report held", "permission")
                self.until(self.boundary + uint(revoke["quiet_tail_samples"], "revoke observation"),
                           "Observe after revoke", "quiet")
            same(self.boundary, self.cycles, "last error observation")
        else:
            self.finish("Remaining work through read failure")

    def retire(self, launch: ScheduledPair, stock: dict) -> None:
        self.until(stock["second_host_cycle"], "Second work through host payment", "result")
        self.marker(self.boundary, "Second host payment", "result")
        self.until(stock["retire_cmd_cycle"], "Prepare retirement", "retire")
        self.until(stock["lower_cmd_cycle"], "Retire admission", "retire")
        self.until(stock["lower_paid_cycle"], "Release lease", "retire")
        self.until(stock["public_paid_cycle"], "Retirement report", "retire")
        self.until(stock["reuse_cycle"], "Confirm empty", "retire")
        self.events.extend(_allocator(stock["retire"], True, stock["lower_cmd_cycle"],
                                      stock["lower_paid_cycle"]))
        source = launch.events.get("SECOND_SOURCE")
        if source:
            self.until(source["close_cmd"], "Prepare close", "permission")
            self.until(source["close_paid"], "Revoke source", "permission")
            self.until(source["ack"], "Close acknowledgement", "permission")
            self.until(self.boundary + uint(source["quiet_tail_samples"], "close observation"),
                       "Observe closure", "quiet")
            same(self.boundary, self.cycles, "last source observation")
        else:
            self.finish("After retirement")

    def run(self, launch: ScheduledPair) -> None:
        stock = launch.events.get("SECOND_TMEM_STOCK")
        if not stock:
            self.finish("Pair execution")
            return
        self.until(stock["first_host_cycle"], "Setup and first host payment", "first")
        self.marker(self.boundary, "First host payment", "result")
        self.until(stock["setup_cmd_cycle"], "Rearm", "setup")
        self.until(stock["setup_paid_cycle"], "Acquire second lease", "setup")
        self.events.extend(_allocator(stock["setup"], False, stock["setup_cmd_cycle"],
                                      stock["setup_paid_cycle"]))
        if "SECOND_SOURCE" in launch.events:
            self.source(launch)
        if launch.failed:
            self.failure(launch)
        else:
            self.retire(launch, stock)


def timeline(launch: ScheduledPair, name: str, attributes: dict) -> Timeline:
    try:
        phases = _Phases(launch.cycles)
        phases.run(launch)
        return Timeline(name, "cycles", launch.cycles, tuple(phases.events), attributes)
    except (KeyError, TypeError, IndexError, ValueError) as error:
        raise ProfileError(f"{name} timeline: {error}") from error
