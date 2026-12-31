# SPDX-License-Identifier: Apache-2.0
"""Explicit PCI model, administrative revisions and per-file reservations."""

from __future__ import annotations

from dataclasses import dataclass

from . import _abi as a
from ._base import API, Owned, bounded, checked, flag, number, optional, payload
from .health import Health, Limits, Quarantine, Sample
from .config import (
    Action, Domain, FaultPolicy, ImageLimits, PUBLIC, Quota, Resources, Retention, Slice, SliceState,
)


@dataclass(frozen=True)
class SliceInfo:
    revision: int
    index: int
    state: SliceState
    spec: Slice
    queues: int
    local_bytes: int
    system_bytes: int
    resets: int
    contexts: int

    @classmethod
    def _load(cls, cell):
        spec = Slice(Resources._load(cell.spec.resources), cell.spec.owner_uid)
        return cls(cell.revision, cell.index, SliceState(cell.state), spec, cell.used.queues,
                   cell.used.local_bytes, cell.used.system_bytes, cell.resets, cell.contexts)


@dataclass(frozen=True)
class Inventory:
    revision: int
    available: Resources
    capabilities: int
    vectors: int
    max_contexts: int
    visible: tuple[SliceInfo, ...]


@dataclass(frozen=True)
class Event:
    sequence: int
    revision: int
    type: int
    slice: int
    context: int
    value: int


@dataclass(frozen=True)
class Events:
    cursor: int
    skipped: int
    records: tuple[Event, ...]


@dataclass(frozen=True)
class Reservation:
    context: int
    revision: int
    slice: int
    ready: bool
    queues: int
    local_bytes: int
    system_bytes: int

    @property
    def lanes(self):
        return tuple(index for index in range(64) if self.queues & (1 << index))


class Runtime:
    """Load one configured libaigpu_drm.so. No device is opened implicitly."""

    def __init__(self, library):
        self._api = API(library)

    @property
    def path(self):
        return self._api.path

    def mock(self, resources=Resources(), *, vectors=4, limits=None):
        """Create an independent software board with simulated physical resources."""
        return self._api.create(Board, "DrmBoardCreate", checked(resources, Resources)._record(),
                                number(vectors, "vectors", PUBLIC), optional(limits, Limits))

    def host(self, *, workers=None, queue_capacity=None, memory_limit=None, staging_limit=None):
        """Create a host scheduler explicitly. Limits default to its configured options."""
        from .host import Context

        options = self._api.query(a.ContextOptions, "ContextOptionsInit")
        for key, value in (("workers", workers), ("queue_capacity", queue_capacity),
                           ("memory_limit", memory_limit), ("staging_limit", staging_limit)):
            if value is not None:
                setattr(options, key, number(value, key))
        return self._api.create(Context, "ContextCreateHost", options)

    def journal(self, retention=None):
        from .images import Journal

        return self._api.create(Journal, "DrmJournalCreate", optional(retention, Retention))

    def _decode(self, kind, operation, source, limits):
        policy = ImageLimits() if limits is None else checked(limits, ImageLimits)
        options = policy._record()
        data = payload(source, maximum=min(ImageLimits().encoded_bytes, options.encoded_bytes))
        return self._api.create(kind, operation, data, len(data), options)

    def image(self, source, *, limits=None):
        from .images import Image

        return self._decode(Image, "DrmImageDecode", source, limits)

    def delta(self, source, *, limits=None):
        from .images import Delta

        return self._decode(Delta, "DrmDeltaDecode", source, limits)

    def marker(self, label):
        """Create a named host graph marker, independent of any stream."""
        from .host import Command

        data = str.encode(checked(label, str), "utf8")
        if b"\0" in data or len(data) > 256:
            raise ValueError("use up to 256 UTF-8 bytes without NULs")
        return self._api.create(Command, "CommandMarker", data)

    def event(self):
        from .host import StreamEvent

        return self._api.create(StreamEvent, "EventCreate")

    def graph(self):
        from .host import Graph

        return self._api.create(Graph, "GraphCreate")


class Board(Owned):
    """Each open file retains its board, even after closing this reference."""

    def open(self, uid=0, *, administrator=False):
        return self._create(File, "DrmBoardOpen", number(uid, "uid", PUBLIC - 1),
                            flag(administrator, "administrator"))

    def publish(self, sample):
        """Publish one simulated sensor report on a board with enabled health limits."""
        self._call("DrmBoardPublish", checked(sample, Sample)._record())

    def audit(self):
        self._call("DrmBoardAudit")

    def unplug(self):
        """Mark the model unavailable to every open file."""
        self._call("DrmBoardUnplug")


class File(Owned):
    """One simulated caller identity and event cursor."""

    def inventory(self):
        snapshot = self._query(a.Snapshot, "DrmFileSnapshot")
        device = snapshot.device
        visible = tuple(SliceInfo._load(s) for i, s in enumerate(snapshot.slices)
                        if snapshot.visible & (1 << i))
        return Inventory(device.layout_revision, Resources._load(device.available),
                         device.capabilities, device.link.active_vectors, device.max_contexts, visible)

    def configure(self, revision, slices):
        """Replace an idle layout. The empty sequence restores the public partition."""
        specs = bounded(slices, 8)
        table = (a.SliceSpec * len(specs))(*(checked(s, Slice)._record() for s in specs))
        return self._query(a.U64, "DrmFileConfigure", number(revision, "revision"), len(table), table).value

    def control(self, revision, index, action):
        value = self._query(a.Slice, "DrmFileControl", number(revision, "revision"),
                            number(index, "slice", 7), checked(action, Action))
        return SliceInfo._load(value)

    def events(self, after=0):
        batch = self._query(a.Events, "DrmFileEvents", number(after, "after"))
        records = tuple(Event(r.sequence, r.revision, r.type, r.slice, r.context, r.value)
                        for r in batch.records[:batch.count])
        return Events(batch.cursor, batch.skipped, records)

    def acknowledge(self, cursor):
        self._call("DrmFileAcknowledge", number(cursor, "cursor"))

    def reserve(self, quota=Quota(), *, policy=FaultPolicy.MANUAL):
        return self._create(Lease, "DrmLeaseCreate", checked(quota, Quota)._record(),
                            checked(policy, FaultPolicy))

    def health(self):
        with self._pin() as (owner,):
            return Health._load(self._api, owner, self._api.query(a.Health, "DrmFileHealth", owner))

    def recover(self, snapshot, clear):
        """Clear specific quarantine latches. Resuming affected slices is separate."""
        with self._pin() as (owner,):
            guard = checked(snapshot, Health)._record(self._api, owner)
            return self._api.query(a.U64, "DrmFileRecover", owner, guard, checked(clear, Quarantine)._record()).value

    def cleanup(self):
        """Copy destructor counters. An unplug can cause failed release attempts."""
        return self._query(a.Cleanup, "DrmFileCleanup")


class Lease(Owned):
    """Private object namespace and physical lanes shared by its derived handles."""

    @property
    def reservation(self):
        value = self._query(a.Context, "DrmLeaseInfo")
        q = value.reservation
        return Reservation(value.handle, value.revision, value.slice, value.state == 1,
                           q.queues, q.local_bytes, q.system_bytes)

    @property
    def policy(self):
        return FaultPolicy(self._query(a.U32, "DrmLeasePolicy").value)

    @policy.setter
    def policy(self, mode):
        self._call("DrmLeaseSetPolicy", checked(mode, FaultPolicy))

    def memory(self):
        return self._query(a.Memory, "DrmLeaseMemory")

    def mappings(self):
        """Return a coherent memory record and address-ordered VM table."""
        value = self._query(a.Mappings, "DrmLeaseMappings")
        return value.memory, tuple(value.mappings[:value.memory.mappings])

    def statistics(self):
        return self._query(a.Statistics, "DrmLeaseStatistics")

    def allocate(self, size, domain=Domain.SYSTEM, *, mapped=False):
        from .region import Region

        flag(mapped, "mapped")
        view = self._create(Region, "DrmAllocate", number(size, "size", minimum=1), checked(domain, Domain))
        if mapped:
            with view:
                return view.map()
        return view

    def owns(self, region):
        from .region import Region

        with self._pin(checked(region, Region)) as (lease, view):
            return bool(self._api.query(a.U32, "DrmLeaseOwns", lease, view).value)

    def cache(self):
        """Return a page manager retaining an independent reference to this lease."""
        from .cache import Cache

        return Cache(self)

    def program(self, instructions):
        from .program import record

        return record(self, instructions)

    def checkpoint(self, bindings, *, limits=None):
        from .images import capture

        return capture(self, bindings, limits)
