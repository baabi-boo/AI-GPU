# SPDX-License-Identifier: Apache-2.0
"""Whole-transfer demand faults, eviction and coherent page surveys."""

from __future__ import annotations

from dataclasses import dataclass, field

from . import _abi as a
from ._base import MAX_SIZE, Owned, checked, flag, number, optional, payload
from .config import Advice, Domain, Location, Pressure, Reclaim, WorkingSet, _resident
from .device import Lease
from .region import Region


@dataclass(frozen=True)
class Fault:
    """One immutable observation. Service requires the same lease reference."""

    ticket: int
    object: int
    page_offset: int
    address: int
    revision: int
    repeats: int
    access: int
    _api: object = field(repr=False)
    _lease: int = field(repr=False)
    _wire: bytes = field(repr=False)

    def _record(self, api, lease):
        if self._api is not api or self._lease != lease:
            raise ValueError("foreign page fault")
        return a.Fault.from_buffer_copy(self._wire)


@dataclass(frozen=True)
class Page:
    object: int
    offset: int
    version: int
    bytes: int
    stamp: int
    location: Location
    advice: Advice
    encoded: int
    accessed: bool
    dirty: bool


@dataclass(frozen=True)
class Before:
    """Driver page state immediately before service or eviction."""

    object: int
    offset: int
    version: int
    location: Location
    stamp: int
    advice: Advice
    encoded: int
    accessed: bool
    dirty: bool

    @classmethod
    def _load(cls, item):
        before = item.before
        if before.domain:
            location = Location.SYSTEM if before.domain == Domain.SYSTEM else Location.LOCAL
        else:
            location = Location.SAVED if before.saved else Location.ABSENT
        return cls(item.range.object, item.range.offset, item.range.version, location,
                   before.stamp, Advice._load(before.advice), before.encoded,
                   bool(before.marks & 1), bool(before.marks & 2))


@dataclass(frozen=True)
class Victim:
    before: Before
    encoded: int

    @classmethod
    def _list(cls, items, count):
        return tuple(cls(Before._load(item), item.encoded) for item in items[:count])


@dataclass(frozen=True)
class Demand:
    before: Before
    access: int
    target: Domain


@dataclass(frozen=True)
class Trim:
    preview: bool
    stamp: int
    eligible: int
    encoded_bytes: int
    victims: tuple[Victim, ...]


@dataclass(frozen=True)
class Service:
    preview: bool
    ticket: int
    stamp: int
    revision: int
    transfer_bytes: int
    evicted_bytes: int
    encoded_bytes: int
    restored_bytes: int
    reclaimed_bytes: int
    assigned_system: int
    assigned_local: int
    deviations: int
    demand: tuple[Demand, ...]
    victims: tuple[Victim, ...]


@dataclass(frozen=True)
class History:
    cursor: int
    lost: int
    saturated: bool
    records: tuple[a.ServiceRecord, ...]


class Survey(Owned):
    """Immutable union of selected page ranges, sorted by object and offset."""

    def totals(self, select=None):
        return self._query(a.PageTotals, "DrmSurveyTotals", optional(select, Reclaim))

    def __len__(self):
        return self.totals().pages

    def page(self, index):
        p = self._query(a.Page, "DrmSurveyAt", number(index, "index"))
        return Page(p.object, p.offset, p.version, p.bytes, p.stamp, Location(p.location),
                    Advice._load(p.advice), p.encoded, bool(p.accessed), bool(p.dirty))

    def __iter__(self):
        for index in range(len(self)):
            yield self.page(index)

    def locate(self, object_id, offset):
        """Find the backing page index of a logical byte if present."""
        result = self._query(a.Size, "DrmSurveyLocate", number(object_id, "object"),
                             number(offset, "offset")).value
        return None if result == MAX_SIZE else result

    def since(self, previous):
        with self._pin(checked(previous, Survey)) as (current, earlier):
            return self._api.query(a.PageChanges, "DrmSurveyCompare", current, earlier)

    def candidates(self, select=None, *, domain=None):
        """Indices in the order used by driver reclamation, excluding retained pages."""
        rule = optional(select, Reclaim)
        target = _resident(domain)
        with self._pin() as (handle,):
            args = ("DrmSurveyCandidates", handle, rule, target)
            size = self._api.query(a.Size, *args, None, 0).value
            result = (a.Size * size)()
            count = self._api.query(a.Size, *args, result, size).value
            if count != size:
                raise RuntimeError("immutable survey changed size")
            return tuple(result)


class Cache:
    """Manage a lease's shared working set, service journal and policy."""

    def __init__(self, lease):
        self._lease = checked(lease, Lease).retain()

    def __enter__(self):
        self._lease.__enter__()
        return self

    def __exit__(self, *args):
        self.close()

    def retain(self):
        return type(self)(self._lease)

    def __copy__(self):
        return self.retain()

    @property
    def closed(self):
        return self._lease.closed

    def close(self):
        self._lease.close()

    def _query(self, kind, operation, *args):
        return self._lease._query(kind, operation, *args)

    def enable(self, policy=WorkingSet()):
        """Select working-set paging for future lease transfers."""
        self._lease._call("DrmCacheEnable", checked(policy, WorkingSet)._record())

    @property
    def policy(self):
        return WorkingSet._load(self._query(a.ServicePolicy, "DrmCachePolicy"))

    def info(self):
        return self._query(a.Cache, "DrmCacheInfo")

    def statistics(self):
        return self._query(a.CacheStats, "DrmCacheStats")

    def history(self, after=0):
        with self._lease._create(Owned, "DrmCacheHistory", number(after, "after")) as history:
            info = history._query(a.HistoryInfo, "DrmHistoryGet")
            records = tuple(history._query(a.ServiceRecord, "DrmHistoryAt", i) for i in range(info.count))
            return History(info.cursor, info.lost, bool(info.saturated), records)

    def survey(self, *regions):
        if len(regions) > 65536:
            raise ValueError("at most 65536 survey ranges")
        for region in regions:
            checked(region, Region)
        with self._lease._pin(*regions) as handles:
            table = (a.Handle * len(regions))(*handles[1:])
            return self._lease._api.create(Survey, "DrmSurveyCreate", handles[0], len(table), table)

    def advise(self, region, advice, *, expected=0):
        settings = checked(advice, Advice)._record()
        with self._lease._pin(checked(region, Region)) as (owner, view):
            self._lease._api.call("DrmCacheAdvise", owner, view, settings, number(expected, "expected"))

    def evict(self, region, *, expected=0):
        with self._lease._pin(checked(region, Region)) as (owner, view):
            return self._lease._api.query(a.Eviction, "DrmCacheEvict", owner, view,
                                          number(expected, "expected"))

    def fill(self, region, pattern, *, expected=0):
        """Commit page-bounded fragments, preserving pattern phase across pages."""
        data = payload(pattern, maximum=16)
        with self._lease._pin(checked(region, Region)) as (owner, view):
            self._lease._api.call("DrmCacheFill", owner, view, data, len(data),
                                  number(expected, "expected"))

    def trim(self, pressure=Pressure(), *, preview=False):
        policy = checked(pressure, Pressure)._record(preview)
        result = self._query(a.Trim, "DrmCacheTrim", policy)
        return Trim(preview, result.stamp, result.eligible, result.encoded_bytes,
                    Victim._list(result.victims, result.count))

    def fault(self):
        """Read the pending ticket. A lease can have at most one."""
        with self._lease._pin() as (lease,):
            api = self._lease._api
            value = api.query(a.Fault, "DrmLeaseFault", lease)
            if not value.ticket:
                return None
            return Fault(value.ticket, value.object, value.page_offset, value.address, value.revision,
                         value.repeats, value.access, api, lease, bytes(value))

    def _ticket(self, fault, operation, *args, result=None):
        with self._lease._pin() as (lease,):
            api = self._lease._api
            value = checked(fault, Fault)._record(api, lease)
            if result is not None:
                return api.query(result, operation, lease, value, *args)
            api.call(operation, lease, value, *args)

    def cancel(self, fault):
        self._ticket(fault, "DrmLeaseCancel")

    def resolve(self, fault, domain):
        """Populate only the faulting page. The original transfer needs resubmission."""
        self._ticket(fault, "DrmLeaseResolve", checked(domain, Domain))

    def service(self, fault, *, preview=False):
        """Plan or service the complete transfer. A preview reserves no pages."""
        value = self._ticket(fault, "DrmCacheService", flag(preview, "preview"), result=a.Service)
        demand = tuple(Demand(Before._load(item), item.access, Domain(item.target))
                       for item in value.demand[:value.requests])
        return Service(preview, value.ticket, value.stamp, value.revision, value.transfer_bytes,
                       value.evicted_bytes, value.encoded_bytes, value.restored_bytes, value.reclaimed_bytes,
                       value.assigned_system, value.assigned_local, value.deviations, demand,
                       Victim._list(value.victims, value.displaced))
