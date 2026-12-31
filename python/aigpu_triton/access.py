# SPDX-License-Identifier: Apache-2.0
"""Prove bounds, per-program ownership and update order for static memory operations."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import math

import numpy as np

from .contracts import Budget, LanguageError, MemoryConflict, Site, require
from .dxa import Transfer
from .index import Index
from .pointer import Pointer


@dataclass(frozen=True, slots=True, eq=False)
class Groups:
    """Stable, equal-address segments of a flattened active lane sequence."""

    unique: np.ndarray
    permutation: np.ndarray
    starts: np.ndarray
    counts: np.ndarray

    @classmethod
    def make(cls, targets: np.ndarray) -> Groups:
        order = np.argsort(targets, kind="stable")
        values, starts, counts = np.unique(targets[order], return_index=True, return_counts=True)
        return cls(values, order, starts, counts)

    @property
    def depth(self) -> int:
        return int(self.counts.max(initial=0))

    def rounds(self) -> np.ndarray:
        """One update per address at each depth. Inactive entries are marked -1."""
        schedule = np.full((self.depth, self.unique.size), -1, dtype=np.int32)
        for step, row in enumerate(schedule):
            live = self.counts > step
            row[live] = self.permutation[self.starts[live] + step]
        return schedule


@dataclass(frozen=True, slots=True, eq=False)
class Access:
    pointer: Pointer
    mask: Index
    lanes: np.ndarray
    targets: np.ndarray
    groups: Groups

    @property
    def width(self) -> int:
        return math.prod(self.pointer.shape)

    @property
    def total(self) -> int:
        return self.pointer.offset.data.size

    @property
    def active(self) -> int:
        return self.targets.size

    @property
    def full(self) -> bool:
        return self.active == self.total

    @property
    def programs(self) -> np.ndarray:
        return self.lanes // self.width

    @property
    def stride(self) -> int | None:
        if self.active < 2:
            return None
        diffs = np.diff(self.targets)
        return int(diffs[0]) if np.all(diffs == diffs[0]) else None

    def safe_offsets(self) -> np.ndarray:
        if self.full:
            return self.pointer.offset.data
        return np.where(self.mask.data, self.pointer.offset.data, 0)

    @classmethod
    def analyze(cls, address: Pointer, mask: Index, budget: Budget) -> Access:
        require(mask.boolean and mask.data.shape == address.offset.data.shape,
                "mask and pointer block must have identical shapes")
        budget.take("memory_sites")
        budget.take("index_elements", address.offset.data.size)
        lanes = np.flatnonzero(mask.data)
        targets = address.offset.data.reshape(-1)[lanes]
        invalid = (targets < 0) | (targets >= address.spec.numel)
        if invalid.any():
            where = int(np.argmax(invalid))
            program, lane = divmod(int(lanes[where]), math.prod(address.shape))
            point = budget.grid.coordinates(program)
            raise LanguageError(f"{address.name}[{int(targets[where])}] outside "
                                f"[0, {address.spec.numel}) in program {point}, lane {lane}")
        return cls(address, mask, lanes, targets, Groups.make(targets))


@dataclass(frozen=True, slots=True)
class Effect:
    site: Site
    action: str
    argument: str
    shape: tuple[int, ...]
    elements: int
    active: int
    unique: int
    max_fan_in: int
    stride: int | None
    first: int | None
    last: int | None
    address_digest: str
    dynamic_predicate: bool
    transfer: Transfer | None
    unavailable: str | None

    @classmethod
    def record(cls, site: Site, action: str, access: Access, *, dynamic: bool = False,
               transfer: Transfer | None = None, unavailable: str | None = None) -> Effect:
        digest = hashlib.sha256()
        digest.update(access.lanes.astype("<u4", copy=False).tobytes())
        digest.update(access.targets.astype("<u4", copy=False).tobytes())
        targets = access.groups.unique
        return cls(site, action, access.pointer.name, access.pointer.shape, access.total,
                   access.active, targets.size, access.groups.depth, access.stride,
                   int(targets[0]) if targets.size else None,
                   int(targets[-1]) if targets.size else None, digest.hexdigest(),
                   dynamic, transfer, unavailable)

    def describe(self) -> dict:
        return {
            "site": asdict(self.site),
            "op": self.action,
            "buffer": self.argument,
            "block": self.shape,
            "elements": self.elements,
            "statically_active": self.active,
            "distinct": self.unique,
            "max_fan_in": self.max_fan_in,
            "active_stride": self.stride,
            "minimum": self.first,
            "maximum": self.last,
            "addresses_sha256": self.address_digest,
            "dynamic_predicate": self.dynamic_predicate,
            "dxa_descriptor": self.transfer.describe() if self.transfer else None,
            "dxa_unavailable": self.unavailable,
        }


_UNSEEN = -1
_SHARED = -2
_ATOMIC = -3


class Ownership:
    """Track all cross-program ordinary aliases, even across disjoint source statements."""

    def __init__(self, name: str, size: int, budget: Budget):
        self.name = name
        budget.take("index_elements", 2 * size)
        self.writers = np.full(size, _UNSEEN, np.int32)
        self.readers = np.full(size, _UNSEEN, np.int32)

    def _check(self, bad: np.ndarray, offsets: np.ndarray, message: str):
        if bad.any():
            target = int(offsets[int(np.argmax(bad))])
            raise MemoryConflict(f"conflicting access to {self.name}[{target}], {message}")

    def read(self, access: Access):
        if not access.active:
            return
        groups = access.groups
        addresses = groups.unique
        owners = access.programs[groups.permutation]
        # Equal-address entries have increasing program IDs by stable sorting.
        first = owners[groups.starts]
        last = owners[groups.starts + groups.counts - 1]
        previous = self.writers[addresses]
        bad = (previous != _UNSEEN) & ((previous != first) | (first != last))
        self._check(bad, addresses, "load after an atomic or another program's store")
        prior = self.readers[addresses]
        shared = (first != last) | ((prior != _UNSEEN) & (prior != first))
        self.readers[addresses] = np.where(shared, _SHARED, first)

    def write(self, access: Access):
        if not access.active:
            return
        self._check(access.groups.counts > 1, access.groups.unique, "overlapping ordinary store lanes")
        owners = access.programs
        addresses = access.targets
        prior = self.writers[addresses]
        self._check((prior != _UNSEEN) & (prior != owners), addresses,
                    "store after an atomic or another program's store")
        readers = self.readers[addresses]
        self._check((readers != _UNSEEN) & (readers != owners), addresses,
                    "store after a load by another program")
        self.writers[addresses] = owners

    def atomic(self, access: Access):
        if not access.active:
            return
        addresses = access.groups.unique
        existing = self.writers[addresses]
        conflict = ((existing != _ATOMIC) & (existing != _UNSEEN)) | (self.readers[addresses] != _UNSEEN)
        self._check(conflict, addresses, "ordinary and atomic accesses cannot overlap")
        self.writers[addresses] = _ATOMIC
