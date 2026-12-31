# SPDX-License-Identifier: Apache-2.0
"""Values accepted by the software board, page manager and checkpoint archive."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

from . import _abi as a
from ._base import checked, flag, number

PAGE_BYTES = 4096
PUBLIC = (1 << 32) - 1
ANY_SLICE = PUBLIC


class Domain(IntEnum):
    SYSTEM = 1
    LOCAL = 2
    MANAGED = 3


class Access(IntEnum):
    READ = 0
    READ_WRITE = 2


class FaultPolicy(IntEnum):
    MANUAL = 0
    SYSTEM = 1
    LOCAL = 2
    PREFER_SYSTEM = 3
    PREFER_LOCAL = 4
    WORKING_SET = 5


class Location(IntEnum):
    ABSENT = 0
    SAVED = 1
    SYSTEM = 2
    LOCAL = 3


class Storage(IntEnum):
    EXACT = 0
    SYSTEM = 1
    COLD = 2


class SliceState(IntEnum):
    ACTIVE = 1
    DRAINING = 2
    STOPPED = 3
    FAULTED = 4


class Action(IntEnum):
    DRAIN = 0
    RESET = 1
    RESUME = 2


class Priority(IntEnum):
    LOW = 0
    NORMAL = 1
    HIGH = 2


def _resident(value):
    if value is None:
        return 0
    if checked(value, Domain) is Domain.MANAGED:
        raise ValueError("resident pages require SYSTEM or LOCAL")
    return value


def _quota(value, name):
    size = number(value, name)
    if size % PAGE_BYTES:
        raise ValueError(f"{name} must be page aligned")
    return size


@dataclass(frozen=True)
class Resources:
    """Physical resource masks and capacity of a board or administrative slice."""

    clusters: int = 15
    cache_banks: int = 15
    channels: int = 3
    queues: int = 255
    local_bytes: int = 64 << 20
    system_bytes: int = 64 << 20

    def _record(self):
        return a.Resources(number(self.clusters, "clusters"), number(self.cache_banks, "cache_banks"),
                           number(self.channels, "channels"), number(self.queues, "queues"),
                           _quota(self.local_bytes, "local_bytes"), _quota(self.system_bytes, "system_bytes"))

    @classmethod
    def _load(cls, item):
        return cls(item.clusters, item.cache_banks, item.channels, item.queues,
                   item.local_bytes, item.system_bytes)


@dataclass(frozen=True)
class Slice:
    """One nonoverlapping board partition. PUBLIC accepts any simulated UID."""

    resources: Resources
    owner_uid: int = PUBLIC

    def _record(self):
        return a.SliceSpec(checked(self.resources, Resources)._record(),
                           number(self.owner_uid, "owner_uid", PUBLIC), 0)


@dataclass(frozen=True)
class Quota:
    """Reserve queue lanes and page budgets. A fixed slice needs a revision."""

    queues: int = 1
    local_bytes: int = 4 << 20
    system_bytes: int = 4 << 20
    required_lanes: int = 0
    slice: int | None = None
    revision: int = 0

    def _record(self):
        slot = ANY_SLICE if self.slice is None else number(self.slice, "slice", 7)
        revision = number(self.revision, "revision")
        if slot != ANY_SLICE and not revision:
            raise ValueError("a fixed slice requires a nonzero layout revision")
        return a.Placement(revision, number(self.required_lanes, "required_lanes"),
                           _quota(self.local_bytes, "local_bytes"), _quota(self.system_bytes, "system_bytes"),
                           number(self.queues, "queues", 64, 1), slot)


@dataclass(frozen=True)
class Window:
    """Half-open Sv48 mapping range. Guards are placement preferences."""

    begin: int = PAGE_BYTES
    end: int = 1 << 47
    alignment: int = PAGE_BYTES
    before: int = 0
    after: int = 0
    high: bool = False

    def _record(self):
        return a.Window(number(self.begin, "begin"), number(self.end, "end"),
                        number(self.alignment, "alignment"), number(self.before, "before"),
                        number(self.after, "after"), flag(self.high, "high"))


@dataclass(frozen=True)
class Advice:
    """Priority zero is the first eligible victim. Retention forbids eviction."""

    priority: int = 0
    preferred: Domain | None = None
    retain: bool = False

    def _record(self):
        return a.Advice(flag(self.retain, "retain"), number(self.priority, "priority", 7),
                        _resident(self.preferred), 0)

    @classmethod
    def _load(cls, item):
        return cls(item.priority, Domain(item.preferred) if item.preferred else None, bool(item.flags & 1))


@dataclass(frozen=True)
class Reclaim:
    """Inclusive thresholds. Zero stamp permits all ages."""

    priority: int = 7
    oldest_through: int = 0
    clean_only: bool = False

    def _record(self):
        return a.Reclaim(number(self.oldest_through, "oldest_through"),
                         number(self.priority, "priority", 7), flag(self.clean_only, "clean_only"))


@dataclass(frozen=True)
class WorkingSet:
    """Enable whole-transfer paging. Eviction requires an explicit selector."""

    domain: Domain | None = None
    eviction: Reclaim | None = None
    fallback: bool = True

    def _record(self):
        flags = flag(self.fallback, "fallback") << 3
        age = priority = 0
        if self.eviction is not None:
            options = checked(self.eviction, Reclaim)._record()
            age = options.oldest_through
            priority = options.priority
            flags |= 2 | (options.clean_only << 2)
        return a.ServicePolicy(age, flags, priority, _resident(self.domain), 0)

    @classmethod
    def _load(cls, item):
        eviction = None
        if item.flags & 2:
            eviction = Reclaim(item.priority, item.oldest_through, bool(item.flags & 4))
        return cls(Domain(item.domain) if item.domain else None, eviction, bool(item.flags & 8))


@dataclass(frozen=True)
class Pressure:
    """Choose a bounded prefix in priority, age and physical page order."""

    limit: int = 32
    minimum: int = 0
    domain: Domain | None = None
    select: Reclaim = Reclaim()

    def _record(self, preview=False):
        rule = checked(self.select, Reclaim)._record()
        limit = number(self.limit, "limit", 32, 1)
        flags = flag(preview, "preview") | (rule.clean_only << 1)
        return a.Pressure(rule.oldest_through, limit, number(self.minimum, "minimum", limit),
                          flags, rule.priority, _resident(self.domain), 0)


@dataclass(frozen=True)
class ImageLimits:
    """Archive ceilings, further bounded by the fixed checkpoint format."""

    storage_bytes: int = 96 << 20
    encoded_bytes: int = 128 << 20
    bindings: int = 1024

    def _record(self):
        return a.ImageLimits(number(self.storage_bytes, "storage_bytes"),
                             number(self.encoded_bytes, "encoded_bytes"),
                             number(self.bindings, "bindings"))


@dataclass(frozen=True)
class Retention:
    """Journal wire byte budget, maximum entries and dependency depth."""

    bytes: int = 128 << 20
    entries: int = 16
    max_deltas: int = 7
    image: ImageLimits = ImageLimits()

    def _record(self):
        return a.Retention(number(self.bytes, "bytes", minimum=1), number(self.entries, "entries", 1024, 1),
                           number(self.max_deltas, "max_deltas", 1023), checked(self.image, ImageLimits)._record())
