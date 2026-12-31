# SPDX-License-Identifier: Apache-2.0
"""Thread-safe publication and request-scoped retention of local decoder adapters."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from threading import Lock

from ..config import ModelConfig
from ..errors import (Closed, Conflict, InvalidModel, NotFound, ResourceLimit, check,
                      identifier, integer, number, state)
from .factors import Adapter, AdapterLimits, Blend


@dataclass(frozen=True, slots=True)
class Reference:
    """Select one installed name. Omit the version for latest at admission."""

    name: str
    coefficient: float = 1.
    version: int | None = None

    def __post_init__(self):
        identifier(self.name, "adapter name", 128)
        value = number(self.coefficient, "adapter coefficient", -1e6, 1e6)
        check(value != 0, "zero adapter coefficient")
        object.__setattr__(self, "coefficient", value)
        if self.version is not None:
            object.__setattr__(self, "version", integer(self.version, "adapter version", 1))


@dataclass(frozen=True, slots=True)
class Selection:
    """One ordered mixture to acquire atomically at engine submission."""

    terms: tuple[Reference, ...]

    def __post_init__(self):
        check(isinstance(self.terms, (list, tuple)) and 0 < len(self.terms) <= 1024,
              "expected a nonempty adapter selection")
        terms = tuple(self.terms)
        check(all(isinstance(t, Reference) for t in terms), "expected adapter references")
        check(len({t.name for t in terms}) == len(terms), "duplicate adapter in selection")
        object.__setattr__(self, "terms", terms)

    @classmethod
    def one(cls, name, *, version=None, coefficient=1.):
        return cls((Reference(name, coefficient, version),))


@dataclass(frozen=True, slots=True)
class Publication:
    """Use expected=0 for new names and a known version to replace or remove."""

    name: str
    adapter: Adapter | None
    expected: int = 0

    def __post_init__(self):
        identifier(self.name, "adapter name", 128)
        check(self.adapter is None or isinstance(self.adapter, Adapter), "expected an adapter")
        object.__setattr__(self, "expected", integer(self.expected, "publication version"))
        check(self.adapter is not None or self.expected, "removal requires an existing version")


@dataclass(frozen=True, slots=True)
class Revision:
    name: str
    version: int
    fingerprint: str
    rank: int
    modules: int
    nbytes: int

    def reference(self, *, coefficient=1.):
        return Reference(self.name, coefficient, self.version)


@dataclass(frozen=True, slots=True)
class BankStats:
    sequence: int
    publications: int
    visible: int
    retired: int
    leased: int
    references: int
    resident_bytes: int
    retired_bytes: int
    peak_bytes: int
    closed: bool


@dataclass(frozen=True, slots=True)
class _Entry:
    revision: Revision
    adapter: Adapter


@dataclass(frozen=True, slots=True, eq=False)
class Binding:
    """Snapshot retained by an engine until the corresponding request finishes."""

    blend: Blend
    revisions: tuple[Revision, ...]

    def namespace(self, caller):
        identifier(caller, "cache namespace")
        # Include the original namespace, ordered coefficients and the
        # *versions*. Even an identical reinstall gets a fresh cache domain.
        record = [caller, self.blend.fingerprint, [(r.name, r.version) for r in self.revisions]]
        digest = hashlib.sha256(json.dumps(record, separators=(",", ":")).encode("ascii"))
        return "adapted:" + digest.hexdigest()


def base_namespace(caller):
    identifier(caller, "cache namespace")
    return "base:" + hashlib.sha256(caller.encode("utf-8")).hexdigest()


class AdapterBank:
    """Publish related adapters together and retire them after their last use.

    The byte budget includes old versions held by live engines. Entries
    count separately even when the caller reuses an Adapter instance.
    Lock scope covers catalog metadata only, never file or model execution.
    """

    def __init__(self, config, *, base_model=None, slots=32, byte_limit=2 << 30,
                 max_bindings=4096, limits=AdapterLimits()):
        check(isinstance(config, ModelConfig), "expected a decoder configuration")
        check(isinstance(limits, AdapterLimits), "expected adapter limits")
        if base_model is not None:
            identifier(base_model, "base model", 2048)
        self.config = config
        self.base_model = base_model
        self.limits = limits
        self.slots = integer(slots, "adapter slots", 1, 1 << 20)
        self.byte_limit = integer(byte_limit, "adapter bank byte limit", 1)
        self.max_bindings = integer(max_bindings, "binding limit", 1, 1 << 24)
        self._lock = Lock()
        self._names = {}
        self._entries = {}
        self._leases = set()
        self._counts = Counter()
        self._next = 1
        self._publications = self._resident = self._peak = 0
        self._closed = False

    def __copy__(self):
        raise TypeError("an adapter bank owns live request references")

    def __deepcopy__(self, memo):
        return self.__copy__()

    def _ensure(self):
        check(not self._closed, "adapter bank closed", Closed)

    def _require(self, name, version=None):
        current = self._names.get(name)
        check(current is not None, f"unknown adapter {name}", NotFound)
        check(version is None or version == current, f"stale adapter version for {name}", Conflict)
        return self._entries[current]

    def get(self, name):
        identifier(name, "adapter name", 128)
        with self._lock:
            self._ensure()
            return self._require(name).revision

    def list(self):
        with self._lock:
            self._ensure()
            return tuple(self._entries[self._names[name]].revision for name in sorted(self._names))

    def publish(self, name, adapter, *, expected=0):
        """Insert one adapter, or replace the specified expected version."""
        check(isinstance(adapter, Adapter), "expected an adapter")
        return self.commit([Publication(name, adapter, expected)])[0]

    def remove(self, name, *, expected):
        self.commit([Publication(name, None, expected)])

    def commit(self, changes):
        """Compare versions and publish an entire revision set or nothing."""
        staged = {}
        for item in changes:
            check(isinstance(item, Publication), "expected a publication")
            check(item.name not in staged, "duplicate name in adapter transaction", Conflict)
            check(len(staged) < 2 * self.slots, "too many adapter changes", ResourceLimit)
            if item.adapter is not None:
                item.adapter.verify(self.config, base_model=self.base_model, limits=self.limits)
            staged[item.name] = item
        check(staged, "empty adapter transaction")
        with self._lock:
            self._ensure()
            names = self._names.copy()
            entries = self._entries.copy()
            cursor = self._next
            updates = []
            for item in staged.values():
                version = names.pop(item.name, 0)
                check(version == item.expected, f"version mismatch for {item.name}", Conflict)
                if version and not self._counts[version]:
                    del entries[version]
                data = item.adapter
                if data is None:
                    updates.append(None)
                    continue
                check(cursor < 1 << 63, "adapter versions exhausted", ResourceLimit)
                revision = Revision(item.name, cursor, data.fingerprint, data.rank, len(data), data.nbytes)
                names[item.name] = cursor
                entries[cursor] = _Entry(revision, data)
                updates.append(revision)
                cursor += 1
            check(len(entries) <= self.slots, "adapter bank full including live versions", ResourceLimit)
            size = sum(item.revision.nbytes for item in entries.values())
            check(size <= self.byte_limit, "adapter byte budget exceeded", ResourceLimit)
            self._names = names
            self._entries = entries
            self._next = cursor
            self._resident = size
            self._peak = max(self._peak, size)
            self._publications += 1
            return tuple(updates)

    def resolve(self, selection):
        """Return versioned selectors for a later compare-and-bind operation."""
        check(isinstance(selection, Selection), "expected an adapter selection")
        check(len(selection.terms) <= self.limits.max_mix, "too many adapter references", ResourceLimit)
        with self._lock:
            self._ensure()
            return Selection(tuple(self._require(t.name, t.version).revision.reference(
                coefficient=t.coefficient) for t in selection.terms))

    def acquire(self, selections):
        """Pin an entire submission under one consistent view of the catalog."""
        items = []
        for selection in selections:
            check(isinstance(selection, Selection), "expected an adapter selection")
            check(len(selection.terms) <= self.limits.max_mix, "too many adapter references", ResourceLimit)
            check(len(items) < self.max_bindings, "too many adapter bindings", ResourceLimit)
            items.append(selection)
        with self._lock:
            self._ensure()
            check(len(items) + len(self._leases) <= self.max_bindings,
                  "adapter binding limit exceeded", ResourceLimit)
            bindings = []
            prepared = {}
            for selection in items:
                found = prepared.get(selection)
                if found is None:
                    revisions = []
                    terms = []
                    for ref in selection.terms:
                        entry = self._require(ref.name, ref.version)
                        revisions.append(entry.revision)
                        terms.append((entry.adapter, ref.coefficient))
                    found = Blend(terms, limits=self.limits), tuple(revisions)
                    prepared[selection] = found
                bindings.append(Binding(*found))
            for binding in bindings:
                self._leases.add(binding)
                self._counts.update(r.version for r in binding.revisions)
            return tuple(bindings)

    def _collect(self, version):
        if self._counts[version]:
            return
        self._counts.pop(version, None)
        entry = self._entries[version]
        if self._names.get(entry.revision.name) != version:
            self._resident -= entry.revision.nbytes
            del self._entries[version]

    def release(self, binding):
        """Release a binding once, including after removal or shutdown."""
        check(isinstance(binding, Binding), "expected an adapter binding")
        with self._lock:
            check(binding in self._leases, "foreign or already released binding", Conflict)
            self._leases.remove(binding)
            for item in binding.revisions:
                self._counts[item.version] -= 1
                self._collect(item.version)

    def snapshot(self):
        with self._lock:
            visible = set(self._names.values())
            retired = self._entries.keys() - visible
            retained = sum(self._entries[n].revision.nbytes for n in retired)
            return BankStats(self._next - 1, self._publications, len(visible), len(retired),
                             len(self._leases), sum(self._counts.values()), self._resident,
                             retained, self._peak, self._closed)

    def audit(self):
        with self._lock:
            expected = Counter(rev.version for lease in self._leases for rev in lease.revisions)
            state(expected == self._counts and all(count > 0 for count in self._counts.values()),
                  "adapter reference counts differ")
            state(self._entries.keys() == set(self._names.values()) | set(expected),
                  "unreferenced or missing adapter")
            state(len(self._entries) <= self.slots and len(self._leases) <= self.max_bindings,
                  "adapter capacity exceeded")
            state(sum(e.adapter.nbytes for e in self._entries.values()) == self._resident,
                  "adapter byte count differs")
            state(self._resident <= self._peak <= self.byte_limit, "adapter memory budget exceeded")
            state(not self._closed or not self._names, "closed catalog still accepts lookups")
            for name, version in self._names.items():
                rev = self._entries[version].revision
                state(name == rev.name and version == rev.version, "adapter identity mismatch")

    def close(self):
        """Stop new admissions. Already pinned requests may run to completion."""
        with self._lock:
            self._closed = True
            self._names.clear()
            for version in tuple(self._entries):
                self._collect(version)

    def __enter__(self):
        with self._lock:
            self._ensure()
        return self

    def __exit__(self, *exc):
        self.close()
