# SPDX-License-Identifier: Apache-2.0
"""Immutable, sequence-owned attention history and explicit slot compatibility checks."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re

from .. import kv, routing
from ..ir import InvalidIR
from ..ir.types import check_name, integer
from ..kv.state import identity
from .plan import Plan


class Conflict(InvalidIR):
    """A request cannot use the named history with the current adapter binding."""


def _key(value):
    name = check_name(value, "sequence key")
    if name == "__metadata__":
        raise InvalidIR("sequence key reserved by safetensors")
    return name


def _bank(model, adapter):
    """A base stream depends on the frozen source, independently of non-base replacements."""
    if adapter == routing.BASE:
        return model.plan.digest
    if adapter not in model.banks:
        raise Conflict(f"unknown decoder adapter {adapter!r}")
    return model.banks[adapter].digest


@dataclass(frozen=True, slots=True)
class Lane:
    """Identity follows the sequence across physical rows, forks and slot publications."""

    key: str
    adapter: str
    bank_sha256: str
    origin: int
    position: int

    def __post_init__(self):
        _key(self.key)
        check_name(self.adapter, "adapter label")
        if type(self.bank_sha256) is not str or not re.fullmatch(r"[0-9a-f]{64}", self.bank_sha256):
            raise InvalidIR("expected a canonical adapter identity")
        integer(self.origin, "initial position", 0, kv.MAX_POSITION)
        integer(self.position, "sequence position", self.origin, kv.MAX_POSITION)

    def require(self, model, adapter):
        if adapter != self.adapter:
            raise Conflict(f"{self.key}: adapter changed from {self.adapter!r} to {adapter!r}, reset required")
        if self.bank_sha256 != _bank(model, adapter):
            raise Conflict(f"{self.key}: adapter payload changed, reset required")

    def describe(self):
        return asdict(self)


def padded(values, count, default=0):
    return tuple(values)+(default,)*(count-len(values))


def _restore(plan, cache, lanes):
    """Install an owner table only alongside matching, fully checked chronological storage."""
    if type(plan) is not Plan or type(cache) is not kv.State or cache.spec != plan.spec:
        raise InvalidIR("incompatible decoder storage")
    count = plan.spec.batch
    if type(lanes) is not tuple or len(lanes) > count or not all(type(lane) is Lane for lane in lanes):
        raise InvalidIR("invalid decoder owner table")
    if len({lane.key for lane in lanes}) != len(lanes):
        raise InvalidIR("repeated sequence in decoder owner table")
    labels = set(plan.router.labels)
    for lane in lanes:
        if lane.adapter not in labels:
            raise InvalidIR("unknown label in decoder owner table")
        if lane.adapter == routing.BASE and lane.bank_sha256 != plan.router.digest:
            raise InvalidIR("base history belongs to a different projection")
    if (cache.position != padded([lane.position for lane in lanes], count)
            or cache.origin != padded([lane.origin for lane in lanes], count)):
        raise InvalidIR("cache chronology disagrees with the sequence owner table")
    result = object.__new__(Snapshot)
    object.__setattr__(result, "plan", plan)
    object.__setattr__(result, "cache", cache)
    object.__setattr__(result, "lanes", lanes)
    object.__setattr__(result, "digest", identity(result.describe()))
    return result


@dataclass(frozen=True, slots=True, init=False)
class Snapshot:
    """Create empty state, advance from a verified response or restore a pinned checkpoint."""

    plan: Plan = field(repr=False)
    cache: kv.State = field(repr=False)
    lanes: tuple[Lane, ...]
    digest: str

    def __init__(self):
        raise InvalidIR("start from a decoder plan or a verified checkpoint")

    @classmethod
    def empty(cls, plan):
        if type(plan) is not Plan:
            raise InvalidIR("expected a decoder plan")
        return _restore(plan, plan.layer.empty(), ())

    @property
    def indices(self):
        return {lane.key: i for i, lane in enumerate(self.lanes)}

    def index(self, key):
        result = self.indices.get(check_name(key, "sequence key"))
        if result is None:
            raise Conflict(f"{key}: no live sequence")
        return result

    def lane(self, key):
        return self.lanes[self.index(key)]

    def view(self, key, tensor):
        """Return just the retained rows of one sequence in chronological order."""
        return self.cache.view(self.index(key), tensor)

    def incompatible(self, model):
        """List histories that require an explicit reset before execution under this model."""
        self.plan.check_model(model)
        return tuple(lane.key for lane in self.lanes if lane.bank_sha256 != _bank(model, lane.adapter))

    def retain(self, keys):
        """Drop or reorder clients without changing the owner of a single token."""
        if type(keys) not in (tuple, list) or len(keys) > len(self.lanes):
            raise InvalidIR("choose a subset of live sequences")
        old = self.indices
        order = []
        for key in keys:
            if check_name(key, "retained sequence") not in old:
                raise Conflict(f"{key}: cannot retain an inactive sequence")
            order.append(old[key])
        if len(set(order)) != len(order):
            raise InvalidIR("fork a sequence explicitly before duplicating its history")
        if tuple(order) == tuple(range(len(self.lanes))):
            return self
        cache = self.cache.remap(padded(order, self.plan.spec.batch, None))
        return _restore(self.plan, cache, tuple(self.lanes[i] for i in order))

    def rewind(self, counts):
        """Remove a named suffix only when the required predecessor has not been evicted."""
        if type(counts) is not dict or not counts:
            raise InvalidIR("expected suffix lengths by sequence key")
        old = self.indices
        lengths = [0]*self.plan.spec.batch
        for key, n in counts.items():
            if check_name(key, "rewind sequence") not in old:
                raise Conflict(f"{key}: cannot rewind an inactive sequence")
            lengths[old[key]] = integer(n, "rewind length", 0, self.plan.spec.capacity)
        cache = self.cache.rewind(lengths)
        lanes = tuple(Lane(l.key, l.adapter, l.bank_sha256, l.origin, cache.position[i])
                      for i, l in enumerate(self.lanes))
        return _restore(self.plan, cache, lanes)

    def describe(self):
        return {
            "plan_sha256": self.plan.digest, "cache_sha256": self.cache.digest,
            "owners": [lane.describe() for lane in self.lanes],
            "retained": self.cache.valid[:len(self.lanes)],
            "evictions": self.cache.evicted[:len(self.lanes)],
            "unused_lanes": self.plan.spec.batch-len(self.lanes),
        }
