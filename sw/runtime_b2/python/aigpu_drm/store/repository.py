# SPDX-License-Identifier: Apache-2.0
"""Durable local publications of coherent software-board tensor bundles."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path

from .._base import checked, flag, number
from ..config import ImageLimits
from ..device import Runtime
from ..tensor import Bundle, Change, Limits, Snapshot
from .catalog import Catalog, Policy
from .directory import Orphan, locked
from .records import Reader


@dataclass(frozen=True, slots=True)
class Publication:
    """Catalog visible after commit plus any cleanup deferred until collect()."""

    catalog: Catalog
    deferred: tuple[str, ...]

    @property
    def latest(self):
        return self.catalog.entries[-1]


@dataclass(frozen=True, slots=True)
class Audit:
    """All retained dependencies were expanded successfully under one read lock."""

    catalog: Catalog
    orphans: tuple[Orphan, ...]
    revisions: int
    tensors: int
    pages: int
    logical_bytes: int

    @property
    def orphan_bytes(self):
        return sum(file.bytes for file in self.orphans)


class Store:
    """A local Linux directory with one linear, bounded publication history.

    Readers hold a shared flock while validating and expanding their
    selected chain. Writers hold an exclusive flock through the final
    catalog fsync. All participating processes must honor this contract.
    Each operation opens and closes its own descriptors.
    """

    def __init__(self, runtime, path, *, limits=ImageLimits()):
        self._runtime = checked(runtime, Runtime)
        self._runtime._api._check_process()
        self._path = Path(path).absolute()
        checked(limits, ImageLimits)._record()
        self._limits = limits
        with locked(self._path) as directory:
            directory.catalog()
            info = os.fstat(directory.fd)
            self._identity = (info.st_dev, info.st_ino)

    @classmethod
    def create(cls, runtime, path, *, policy=Policy(), limits=ImageLimits()):
        """Exclusively create one private directory below an existing parent."""
        checked(runtime, Runtime)._api._check_process()
        checked(limits, ImageLimits)._record()
        initial = Catalog(0, checked(policy, Policy), ())
        initial.validate()
        location = Path(path).absolute()
        location.mkdir(mode=0o700)
        with locked(location, exclusive=True) as directory:
            directory.publish(initial)
        fd = os.open(location.parent, os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return cls(runtime, location, limits=limits)

    @property
    def path(self):
        return self._path

    @property
    def limits(self):
        return self._limits

    @contextmanager
    def _read(self, *, exclusive=False):
        self._runtime._api._check_process()
        with locked(self._path, exclusive=exclusive, identity=self._identity) as directory:
            yield Reader(directory, self._runtime, self._limits)

    def catalog(self):
        """Read only index metadata without loading any payloads."""
        with self._read() as reader:
            return reader.catalog

    def read(self, revision=0):
        """Restore a typed snapshot by number or label. Zero selects the current tip."""
        with self._read() as reader:
            return reader.read(revision)

    def export(self, revision=0):
        """Read exactly one stored envelope, preserving any delta dependency."""
        with self._read() as reader:
            return reader.export(reader.catalog.lookup(revision))

    def _source(self, archive):
        with archive.native() as data:
            if data._api is not self._runtime._api:
                raise ValueError("archive belongs to a different runtime")

    def append(self, snapshot, *, expected=None, generation=None, label="", incremental=True):
        """Serialize one coherent tensor snapshot, retaining a bounded history."""
        flag(incremental, "incremental")
        with checked(snapshot, Snapshot).retain() as image:
            self._source(image)
            with self._read(exclusive=True) as reader:
                reader.catalog.guard(expected=expected, generation=generation)
                record = reader.candidate(image, label=label, incremental=incremental)
                return Publication(*reader.publish(reader.catalog.policy, newest=record, target=image))

    def capture(self, bundle, *, versions=None, **publication):
        """Snapshot storage before taking the catalog lock, then validate revision guards."""
        with checked(bundle, Bundle).snapshot(expected=versions, limits=self._limits) as image:
            return self.append(image, **publication)

    def apply(self, change, *, expected, generation=None, label=""):
        """Apply a change only at its specified base. Retention may promote it to full."""
        revision = number(expected, "expected", minimum=1)
        with checked(change, Change).retain() as delta, self._read(exclusive=True) as reader:
            self._source(delta)
            reader.catalog.guard(expected=revision, generation=generation)
            with reader.read() as previous, previous.apply(delta, limits=self._limits) as image:
                record = reader.candidate(image, label=label, incremental=True, base=previous)
                return Publication(*reader.publish(reader.catalog.policy, newest=record, target=image))

    def compact(self, earliest=0, *, generation=None):
        """Remove the prefix before earliest, promoting its first survivor when necessary."""
        with self._read(exclusive=True) as reader:
            reader.catalog.guard(generation=generation)
            keep = reader.catalog.lookup(earliest)
            if keep.number == reader.catalog.earliest:
                return Publication(reader.catalog, ())
            return Publication(*reader.publish(reader.catalog.policy, earliest=keep.number))

    def resize(self, policy, *, generation):
        """Change retention with a required metadata guard. The tip must still fit."""
        checked(policy, Policy)
        serial = number(generation, "generation")
        with self._read(exclusive=True) as reader:
            reader.catalog.guard(generation=serial)
            if not reader.catalog.entries:
                raise ValueError("set initial retention when creating an empty store")
            if reader.catalog.policy == policy:
                return Publication(reader.catalog, ())
            return Publication(*reader.publish(policy))

    def compare(self, source, target=0, *, names=None, max_bytes=128 << 20, limits=Limits()):
        """Compare two logical states from a single observation of the catalog.

        max_bytes limits the sum of comparable tensor sizes on one side.
        Optional formats are compared as bits without a numeric plugin.
        """
        from .compare import compare

        with self._read() as reader:
            a = reader.catalog.lookup(source).number
            b = reader.catalog.lookup(target).number
            with reader.read(a) as left, reader.read(b) as right:
                return compare(a, b, left, right, names, max_bytes, limits)

    def audit(self):
        """Validate every revision, including expanded deltas, and count orphans."""
        tensors = pages = logical = 0

        def observe(entry, image):
            nonlocal tensors, pages, logical
            tensors += len(image.schema)
            pages += image.info().pages
            logical += image.schema.logical_bytes

        with self._read() as reader:
            if reader.catalog.entries:
                with reader.replay(reader.catalog.entries, visit=observe):
                    pass
            orphans = reader.directory.unreferenced(reader.catalog)
            return Audit(reader.catalog, orphans, len(reader.catalog.entries), tensors, pages, logical)

    def collect(self, *, remove=False, generation=None):
        """List unreferenced store records. Explicit remove=True deletes regular orphans."""
        flag(remove, "remove")
        with self._read(exclusive=remove) as reader:
            reader.catalog.guard(generation=generation)
            entries = reader.directory.unreferenced(reader.catalog)
            if remove:
                reader.directory.collect(entries)
            return entries

    def send(self, stream, *, first=None, last=0, generation=None):
        """Write a self-contained history interval to a blocking binary stream.

        The store holds a shared directory lock. Stream callbacks must
        avoid requesting a conflicting lock. Discard partial output on
        error and consume the receipt only upon successful completion.
        """
        from .stream import send

        with self._read() as reader:
            reader.catalog.guard(generation=generation)
            return send(reader, stream, first, last)

    def receive(self, stream, *, end=True):
        """Install a complete stream atomically into an empty store.

        Keep the local policy, preserving source revisions, labels and
        generation. A failed import leaves the empty catalog in place
        unless the directory sync failed after the catalog rename.
        """
        from .stream import receive

        flag(end, "end")
        with self._read(exclusive=True) as reader:
            return receive(reader, stream, end)

    def checkout(self, file, revision=0, **restore):
        """Restore work outside the file lock with an optimistic publication guard."""
        with self._read() as reader:
            entry = reader.catalog.lookup(revision)
            image = reader.read(entry.number)
        with image, image.restore(file, **restore) as bundle:
            return Checkout(self, entry.number, bundle)


class Checkout:
    """A restored private lease. Only commit() can advance the store."""

    def __init__(self, store, base, bundle):
        self._store = checked(store, Store)
        self._base = number(base, "base", minimum=1)
        self._bundle = checked(bundle, Bundle).retain()

    @property
    def base(self):
        return self._base

    @property
    def closed(self):
        return self._bundle.closed

    def close(self):
        self._bundle.close()

    def __enter__(self):
        self._bundle.__enter__()
        return self

    def __exit__(self, *args):
        self.close()

    def retain(self):
        return type(self)(self._store, self._base, self._bundle)

    def __copy__(self):
        return self.retain()

    def bundle(self):
        return self._bundle.retain()

    def commit(self, *, versions=None, label="", incremental=True):
        """A stale base never overwrites the current state."""
        return self._store.capture(self._bundle, versions=versions, expected=self._base, label=label,
                                   incremental=incremental)
