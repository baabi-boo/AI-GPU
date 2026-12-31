# SPDX-License-Identifier: Apache-2.0
"""Plan exact ownership changes over a union of two rectangular shard layouts."""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
import struct
from types import MappingProxyType

from .._util import instance, integer
from ..managed import Placement
from ..managed.protocol import encode
from ..shards import Box
from . import membership, windows as batching
from .membership import Bridge


@dataclass(frozen=True, slots=True)
class Limits:
    """Bound per-rank staging in each direction and deterministic planning effort."""

    window: int = 4 << 20
    rounds: int = 1024
    cells: int = 1 << 20
    pairs: int = 1 << 20
    blocks: int = 1 << 17

    def __post_init__(self):
        for name, cap in (("window", 128 << 20), ("rounds", 4096), ("cells", 1 << 23),
                          ("pairs", 1 << 24), ("blocks", 1 << 20)):
            object.__setattr__(self, name, integer(getattr(self, name), name, cap, 1))


@dataclass(frozen=True, slots=True)
class Block:
    """One field intersection. Coordinates are relative to the respective local shards."""

    name: str
    read: Box
    write: Box
    start: int
    size: int

    @property
    def stop(self):
        return self.start + self.size


@dataclass(frozen=True, slots=True)
class Channel:
    """The concatenation of one worker pair's blocks in canonical field order."""

    blocks: tuple[Block, ...]
    ends: tuple[int, ...]

    def parts(self, segment):
        """Return (block, block offset, buffer offset, length) for the given window."""
        index = bisect_right(self.ends, segment.start)
        cursor = segment.start
        while cursor < segment.stop:
            block = self.blocks[index]
            size = min(block.stop, segment.stop) - cursor
            yield block, cursor - block.start, cursor - segment.start, size
            cursor += size
            index += 1


@dataclass(frozen=True, slots=True)
class Work:
    """Logical bytes at one physical rank, excluding board and native CCL storage."""

    read: int
    write: int
    retained: int
    peak_send: int
    peak_receive: int
    peak_staging: int

    @property
    def outbound(self):
        return self.read - self.retained

    @property
    def inbound(self):
        return self.write - self.retained

    @property
    def arrays(self):
        return self.read + self.write + self.peak_staging


def _overlaps(source, destination, limits):
    if len(source) * source.size * destination.size > limits.pairs:
        raise ValueError("tensor intersection budget exceeded")
    source.schema.require_same(destination.schema)
    groups = defaultdict(list)
    counts = [[0] * destination.size for _ in range(source.size)]
    count = 0
    for name, field in source.items():
        for i, sender in enumerate(field.mapping.boxes):
            if not sender.volume:
                continue
            for j, receiver in enumerate(destination[name].mapping.boxes):
                overlap = sender.intersection(receiver)
                if overlap is None:
                    continue
                count += 1
                if count > limits.blocks:
                    raise ValueError("handoff block budget exceeded")
                width = overlap.volume * field.scalar.width
                groups[i, j].append(Block(name, overlap.relative_to(sender),
                                          overlap.relative_to(receiver), counts[i][j], width))
                counts[i][j] += width
    for row, placement in ((counts, source), (zip(*counts), destination)):
        for rank, parts in enumerate(row):
            if sum(parts) != placement.local(rank).logical_bytes:
                raise RuntimeError("incomplete handoff coverage")
    channels = {key: Channel(tuple(items), tuple(block.stop for block in items))
                for key, items in groups.items()}
    return MappingProxyType(channels), tuple(map(tuple, counts))


@dataclass(frozen=True, slots=True, init=False)
class Ownership:
    """Compare two field placements before choosing the physical membership.

    Counts use the original logical rank spaces. The matrix can be
    rectangular even when multiple workers stay in both groups.
    """

    source: Placement
    destination: Placement
    limits: Limits
    channels: MappingProxyType
    counts: tuple[tuple[int, ...], ...]

    def __init__(self, source, destination, *, limits=Limits()):
        instance(source, Placement, "source")
        instance(destination, Placement, "destination")
        instance(limits, Limits, "handoff limits")
        channels, counts = _overlaps(source, destination, limits)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "destination", destination)
        object.__setattr__(self, "limits", limits)
        object.__setattr__(self, "channels", channels)
        object.__setattr__(self, "counts", counts)

    @property
    def blocks(self):
        return sum(len(stream.blocks) for stream in self.channels.values())

    def choose(self, *, before=None, hosts=None, allowed=None):
        """Minimize remote bytes by an exact assignment of target ranks to hosts.

        before lists current workers in logical rank order. hosts
        lists the physical participants in the next group, in tie
        breaking order. Both default to a prefix from worker zero.
        allowed maps selected destination ranks to eligible members
        of hosts, e.g. workers with adequate board capacity.
        """
        return membership.choose(self.counts, before, hosts, allowed)

    def bind(self, bridge=None):
        """Build the transfer schedule with either an explicit bridge or prefix membership."""
        if bridge is None:
            bridge = Bridge.prefix(self.source.size, self.destination.size)
        return Schedule(self, bridge)


def _physical(ownership, bridge):
    size = bridge.size
    streams = {}
    retained = [0] * size
    remote = [[0] * size for _ in range(size)]
    for (i, j), channel in ownership.channels.items():
        a, b = bridge.before[i], bridge.after[j]
        streams[a, b] = channel
        if a == b:
            retained[a] = ownership.counts[i][j]
        else:
            remote[a][b] = ownership.counts[i][j]
    return MappingProxyType(streams), tuple(retained), tuple(map(tuple, remote))


def _workload(remote, retained, rounds):
    work = []
    for index, (row, column) in enumerate(zip(remote, zip(*remote))):
        send = [step.input_bytes[index] for step in rounds]
        receive = [step.output_bytes[index] for step in rounds]
        peak = max((a + b for a, b in zip(send, receive)), default=0)
        kept = retained[index]
        work.append(Work(kept + sum(row), kept + sum(column), kept,
                         max(send, default=0), max(receive, default=0), peak))
    return tuple(work)


@dataclass(frozen=True, slots=True, init=False)
class Schedule:
    """Bounded staging plan, indexed by the physical ranks of the bridge."""

    ownership: Ownership
    bridge: Bridge
    channels: MappingProxyType
    counts: tuple[tuple[int, ...], ...]
    windows: tuple[batching.Window, ...]
    _work: tuple[Work, ...]

    def __init__(self, ownership, bridge):
        instance(ownership, Ownership, "ownership")
        instance(bridge, Bridge, "bridge").check(ownership.source.size, ownership.destination.size)
        streams, retained, remote = _physical(ownership, bridge)
        rounds = batching.plan(remote, ownership.limits)
        work = _workload(remote, retained, rounds)
        object.__setattr__(self, "ownership", ownership)
        object.__setattr__(self, "bridge", bridge)
        object.__setattr__(self, "channels", streams)
        object.__setattr__(self, "counts", remote)
        object.__setattr__(self, "windows", rounds)
        object.__setattr__(self, "_work", work)

    @property
    def source(self):
        return self.ownership.source

    @property
    def destination(self):
        return self.ownership.destination

    @property
    def size(self):
        return self.bridge.size

    @property
    def retained(self):
        """Total local copy bytes."""
        return sum(work.retained for work in self._work)

    @property
    def transferred(self):
        """Remote tensor payload before any socket framing or link forwarding."""
        return sum(work.outbound for work in self._work)

    def work(self, rank):
        return self._work[integer(rank, "physical rank", self.size - 1)]

    def signature(self):
        # Only window size affects the wire schedule. Planning effort
        # limits are local admission preferences.
        config = struct.pack("<4sI", b"ELW1", self.ownership.limits.window)
        return encode((config, self.source.encode(), self.destination.encode(), self.bridge.encode()))

    def reverse(self):
        """Compile the inverse ownership change for this same worker union."""
        return Ownership(self.destination, self.source,
                         limits=self.ownership.limits).bind(self.bridge.reverse())
