# SPDX-License-Identifier: Apache-2.0
"""Generation-bound snapshots and independent branches of a sharded checkpoint."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path

from aigpu_drm.store import Conflict, Corrupt, Full
from aigpu_drm.store.directory import _WRITE

from .._util import instance, integer
from ..elastic import Limits
from ..managed import Budget
from . import frames, manifest, repository
from .catalog import Catalog, MAX_ENTRIES, MAX_MANIFEST, MAX_U64, Retention, Revision, filename
from .collective import Vault
from .numerics import Rules
from .rows import RowLimits, gather

_COPY_SIZE = 1 << 20


@dataclass(frozen=True, slots=True)
class Verification:
    """Work in a complete decode, including every owner digest."""

    entry: Revision
    frames: int
    compressed: int

    @property
    def files(self):
        return self.entry.owners.bit_count() + 1

    @property
    def logical(self):
        return self.entry.logical

    @property
    def bytes(self):
        return self.entry.bytes


@dataclass(frozen=True, slots=True)
class Selection:
    """A prospective branch. Its revision history is a contiguous suffix ending at the point."""

    entries: tuple[Revision, ...]
    policy: Retention

    @property
    def tip(self):
        return self.entries[-1]

    @property
    def bytes(self):
        """Space subject to retention, excluding the catalog and filesystem overhead."""
        return sum(entry.bytes for entry in self.entries)

    @property
    def logical(self):
        return sum(entry.logical for entry in self.entries)

    @property
    def files(self):
        return sum(1 + entry.owners.bit_count() for entry in self.entries)

    @property
    def headroom(self):
        return self.policy.bytes - self.bytes

    def _state(self, initial):
        # A branch starts at the publication of its tip even if the
        # source was subsequently extended or its retention changed.
        return Catalog(initial.repository, self.tip.generation, self.policy, self.entries)


@dataclass(frozen=True, slots=True)
class Branch:
    """A published independent vault with a complete post-copy readback for each revision."""

    source: Point
    tip: Point
    selection: Selection
    verified: tuple[Verification, ...]

    @property
    def vault(self):
        return self.tip.vault

    @property
    def frames(self):
        return sum(part.frames for part in self.verified)

    @property
    def compressed(self):
        return sum(part.compressed for part in self.verified)


@dataclass(frozen=True, slots=True)
class Point:
    """A revision selected at one catalog generation. Holding a point holds no descriptors.

    Changes to the source catalog, including retention-only updates,
    invalidate the point. Create another snapshot to observe newer work.
    """

    vault: Vault
    generation: int
    entry: Revision

    def __post_init__(self):
        instance(self.vault, Vault, "vault")
        instance(self.entry, Revision, "snapshot entry")
        serial = integer(self.generation, "snapshot generation", MAX_U64, self.entry.generation)
        object.__setattr__(self, "generation", serial)

    @contextmanager
    def _pin(self):
        with self.vault._pin(generation=self.generation) as (directory, state):
            if state.lookup(self.entry.number) != self.entry:
                raise Conflict("checkpoint revision differs from the snapshot")
            yield directory, state

    def inspect(self):
        """Read and verify the schema and part descriptors without opening any owner file."""
        with self._pin() as (directory, _):
            return manifest.load(directory, self.entry)

    def verify(self):
        """Verify this revision alone without allocating any logical tensors."""
        with self._pin() as (directory, _):
            return _verify(directory, self.entry)

    def select(self, *, history=1, policy=None):
        """Compute a branch's exact publication size without opening any owner file.

        The requested history includes the selected revision. An
        unavailable or unaffordable prefix is an error.
        """
        with self._pin() as (_, state):
            return _select(state, self.entry, history, policy)

    def branch(self, path, *, history=1, policy=None):
        """Copy an exact history into an exclusive new vault and verify it before publication.

        Once the private destination has been initialized, a failed
        copy may leave files reclaimable by Vault.collect. A directory
        fsync failure after the rename raises CommitUncertain. Inspect
        the new catalog before retrying in either case.
        """
        with self._pin() as (directory, state):
            selection = _select(state, self.entry, history, policy)
            target = Path(path).absolute()
            if target.parent.resolve(strict=True).is_relative_to(self.vault.path.resolve(strict=True)):
                raise ValueError("a branch must be outside its source vault")
            result = Vault.create(target, policy=selection.policy)
            with result._pin(exclusive=True, generation=0) as (destination, initial):
                catalog = selection._state(initial)
                checks = tuple(_replicate(directory, destination, entry) for entry in selection.entries)
                repository._publish(destination, catalog)
                tip = Point(result, catalog.generation, catalog.lookup())
                return Branch(self, tip, selection, checks)

    def estimate_rows(self, request, *, limits=RowLimits(), budget=Budget()):
        """Read relevant owner indices and calculate exact selected frame costs."""
        return gather(self, request, limits, budget, estimate=True)

    def rows(self, request, *, bits=False, limits=RowLimits(), budget=Budget()):
        """Gather first-axis rows from a mapping of field names to ordered integer indices.

        A scalar has one row numbered zero. Duplicate indices repeat in
        the result. Raw bits also work for optional storage encodings
        without the corresponding numeric dtype package.
        """
        return gather(self, request, limits, budget, bits=bits)

    def compare(self, other, *, rules=Rules(), placement=None, limits=Limits(), budget=Budget()):
        """Use this point as reference. Compare logical fields across any two vaults.

        Default comparisons require exact storage bits in every
        component. A comparison placement controls RAM use independently
        of the two stored topologies. Both snapshots are revalidated.
        """
        from .diagnostics import compare

        return compare(self, instance(other, Point, "other snapshot"), rules, placement, limits, budget)


def _select(state, entry, history, policy):
    count = integer(history, "history", MAX_ENTRIES, 1)
    stop = entry.number - state.earliest + 1
    if stop < count:
        raise ValueError("requested checkpoint history is unavailable")
    retention = state.policy if policy is None else instance(policy, Retention, "retention")
    result = Selection(state.entries[stop - count:stop], retention)
    if count > retention.entries or result.bytes > retention.bytes:
        raise Full("requested checkpoint history exceeds target retention")
    return result


def _verify(directory, entry, expected=None):
    data = directory.read(entry.manifest, MAX_MANIFEST, exact=entry.manifest_bytes)
    if expected is not None and data != expected:
        raise Corrupt("copied manifest differs from its source")
    record = manifest.decode(data, entry)
    total = compressed = 0
    for rank in entry.parts():
        with frames.opened(directory, record, rank) as reader:
            total += reader.count
            compressed += reader.audit()
    return Verification(entry, total, compressed)


@contextmanager
def _create(directory, name):
    fd = os.open(name, _WRITE, 0o600, dir_fd=directory.fd)
    try:
        yield fd
        os.fsync(fd)
    finally:
        os.close(fd)


def _replicate(source, target, entry):
    data = source.read(entry.manifest, MAX_MANIFEST, exact=entry.manifest_bytes)
    record = manifest.decode(data, entry)
    for rank in entry.parts():
        with frames.opened(source, record, rank) as reader:
            name = filename(entry.nonce, rank)
            with _create(target, name) as fd:
                length = reader.part.stored
                for pos in range(0, length, _COPY_SIZE):
                    chunk = frames._pread(reader.fd, min(length - pos, _COPY_SIZE), pos)
                    frames._pwrite(fd, chunk, pos)
                    del chunk
    with _create(target, entry.manifest) as fd:
        frames._pwrite(fd, data, 0)
    return _verify(target, entry, data)
