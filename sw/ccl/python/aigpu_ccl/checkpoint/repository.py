# SPDX-License-Identifier: Apache-2.0
"""Linux private-directory lifecycle and offline checkpoint inspection."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
import struct

from aigpu_drm.store import CommitUncertain, Corrupt, Orphan
from aigpu_drm.store.directory import Directory, _DIR, locked

from .._util import instance, integer
from ..elastic import Limits
from ..managed import Budget
from . import catalog, frames, manifest
from .catalog import Catalog, MAX_U64, Retention
from .recover import Restore

_INDEX = "catalog.ags"
_PAYLOAD = re.compile(r"(?:manifest-[0-9a-f]{32}|part-[0-9a-f]{32}-[0-7][0-9a-f])\.ags")
_TEMP = re.compile(r"\.publishing-[0-9a-f]{32}")


@dataclass(frozen=True, slots=True)
class Publication:
    catalog: Catalog
    deferred: tuple[str, ...]

    @property
    def latest(self):
        return self.catalog.entries[-1]


@dataclass(frozen=True, slots=True)
class Audit:
    """All retained manifests and logical owner streams verified under one read lock."""

    catalog: Catalog
    orphans: tuple[Orphan, ...]
    files: int
    logical: int
    frames: int
    compressed: int

    @property
    def orphan_bytes(self):
        return sum(file.bytes for file in self.orphans)


def _index(directory):
    return catalog.decode(directory.read(_INDEX, catalog.MAX_INDEX))


def _publish(directory, state):
    """The authoritative index changes only after all referenced names are durable."""
    staged = directory._stage(state.encode())
    os.fsync(directory.fd)
    os.replace(staged, _INDEX, src_dir_fd=directory.fd, dst_dir_fd=directory.fd)
    try:
        os.fsync(directory.fd)
    except OSError as error:
        raise CommitUncertain(state, error) from error


def _retire(directory, previous, state):
    """Unlink evicted records only after the index rename has reached stable storage."""
    pending = []
    for entry in previous.entries:
        if entry.number >= state.earliest:
            break
        for name in entry.files():
            try:
                os.unlink(name, dir_fd=directory.fd)
            except FileNotFoundError:
                continue
            except OSError:
                pending.append(name)
    return Publication(state, tuple(pending))


def commit(directory, previous, entry, data):
    """Publish an assembled revision. A failed attempt can leave only orphan candidates."""
    state = previous.append(entry)
    staged = directory._stage(data)
    os.link(staged, entry.manifest, src_dir_fd=directory.fd, dst_dir_fd=directory.fd)
    os.unlink(staged, dir_fd=directory.fd)
    _publish(directory, state)
    return _retire(directory, previous, state)


def _orphans(directory, state):
    live = {name for entry in state.entries for name in entry.files()}
    candidates = []
    with os.scandir(directory.fd) as listing:
        for item in listing:
            if item.name in live:
                continue
            temporary = bool(_TEMP.fullmatch(item.name))
            if not temporary and not _PAYLOAD.fullmatch(item.name):
                continue
            report = item.stat(follow_symlinks=False)
            if stat.S_ISREG(report.st_mode):
                candidates.append(Orphan(item.name, report.st_size, temporary))
    return tuple(sorted(candidates, key=lambda entry: entry.name))


class Repository:
    """An immutable directory binding. Every call checks both inode and repository UUID."""

    def __init__(self, path):
        self._path = Path(path).absolute()
        with locked(self._path) as directory:
            info = os.fstat(directory.fd)
            self._identity = (info.st_dev, info.st_ino)
            self._uuid = _index(directory).repository

    @classmethod
    def create(cls, path, *, policy=Retention()):
        """Create an exclusive mode-0700 vault below an existing private parent."""
        initial = Catalog(os.urandom(16), 0, instance(policy, Retention, "retention"), ())
        location = Path(path).absolute()
        location.mkdir(mode=0o700)
        with locked(location, exclusive=True) as directory:
            _publish(directory, initial)
        parent = os.open(location.parent, os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
        return cls(location)

    @property
    def path(self):
        return self._path

    @property
    def identity(self):
        return struct.pack("<QQ16s", *self._identity, self._uuid)

    def _state(self, directory, generation):
        state = _index(directory)
        if state.repository != self._uuid:
            raise Corrupt("checkpoint repository identity changed")
        state.guard(generation)
        return state

    @contextmanager
    def _pin(self, exclusive=False, generation=None):
        with locked(self.path, exclusive=exclusive, identity=self._identity) as directory:
            yield directory, self._state(directory, generation)

    @contextmanager
    def _join(self, tx, leader, generation, exclusive):
        """One directory lock per whole group, with a separate pinned fd per follower.

        All ranks must agree on the directory identity and elected
        leader before entering. No follower blocks on its own group's
        exclusive flock. The last group barrier precedes leader unlock.
        """
        if tx.rank == leader:
            with self._pin(exclusive, generation) as pinned:
                tx.barrier("locked")
                yield pinned
            return
        fd = os.open(self.path, _DIR)
        try:
            info = os.fstat(fd)
            if (info.st_dev, info.st_ino) != self._identity:
                raise OSError("checkpoint directory changed since opening")
            tx.barrier("locked")
            directory = Directory(fd)
            yield directory, self._state(directory, generation)
        finally:
            os.close(fd)

    def catalog(self):
        """Read an immutable observation without opening a manifest or owner file."""
        with self._pin() as (_, state):
            return state

    def inspect(self, revision=0, *, generation=None):
        """Resolve one revision and verify its manifest without reading tensor data."""
        with self._pin(generation=generation) as (directory, state):
            return manifest.load(directory, state.lookup(revision))

    def estimate(self, placement, *, revision=0, generation=None, limits=Limits()):
        """Predict exact frame reads for all target ranks using only owner indices.

        For an optimizer checkpoint supply the program's storage
        placement, which includes counters and state slots.
        """
        with self._pin(generation=generation) as (directory, state):
            entry = state.lookup(revision)
            plan = Restore(manifest.load(directory, entry), placement, limits)
            return tuple(plan.walk(directory, rank) for rank in range(placement.size))

    def audit(self):
        """Decode all retained payloads and report abandoned publication attempts."""
        files = logical = total = compressed = 0
        with self._pin() as (directory, state):
            for entry in state.entries:
                record = manifest.load(directory, entry)
                logical += entry.logical
                for rank in entry.parts():
                    with frames.opened(directory, record, rank) as reader:
                        files += 1
                        total += reader.count
                        compressed += reader.audit()
            return Audit(state, _orphans(directory, state), files, logical, total, compressed)

    def collect(self, *, generation=None, remove=False):
        """List regular unreferenced files, or remove the scanned set under one lock."""
        if type(remove) is not bool:
            raise TypeError("remove must be bool")
        with self._pin(remove, generation) as (directory, state):
            entries = _orphans(directory, state)
            if remove:
                directory.collect(entries)
            return entries

    def resize(self, policy, *, generation):
        """Change retention while preserving at least the tip. Requires an exact generation."""
        instance(policy, Retention, "retention")
        serial = integer(generation, "generation", MAX_U64)
        with self._pin(True, serial) as (directory, previous):
            if not previous.entries:
                raise ValueError("set retention when creating a new repository")
            if policy == previous.policy:
                return Publication(previous, ())
            state = previous.resize(policy)
            _publish(directory, state)
            return _retire(directory, previous, state)

    def compact(self, *, generation, earliest=0):
        """Discard revisions before earliest. The default retains the latest revision alone."""
        serial = integer(generation, "generation", MAX_U64)
        with self._pin(True, serial) as (directory, previous):
            entry = previous.lookup(earliest)
            if entry.number == previous.earliest:
                return Publication(previous, ())
            entries = previous.entries[entry.number - previous.earliest:]
            state = Catalog(previous.repository, previous.next_generation(), previous.policy, entries)
            _publish(directory, state)
            return _retire(directory, previous, state)

    def compare(self, first, second=0, *, generation=None, placement=None, limits=Limits(),
                budget=Budget()):
        """Compare logical bits under one catalog read, holding one partition pair at a time.

        The default comparison partition is the second revision's
        storage map. A finer map can trade repeated frame reads for
        a smaller array charge without changing the result.
        """
        from .compare import compare

        with self._pin(generation=generation) as (directory, state):
            left = state.lookup(first)
            right = state.lookup(second)
            return compare(directory, left, right, placement, limits, budget)
