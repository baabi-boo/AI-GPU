# SPDX-License-Identifier: Apache-2.0
"""Launch order, resource envelopes and the optional shared recovery cursor."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .. import checkpoint as cp
from .. import rankbench
from .._abi import MAX_RANKS
from .._util import choice, instance, integer
from ..rankbench.continuity import digest
from ..rankbench.settings import MAX_PHASES
from ..sparse.layout import LIMIT


SIDES = ("baseline", "proposed")
MAX_REPORT = 512 << 20


@dataclass(frozen=True, slots=True)
class Restart:
    """One exact repository observation and the training cursor it must restore."""

    point: cp.Point
    updates: int
    boundary: rankbench.Boundary | None = None

    def __post_init__(self):
        instance(self.point, cp.Point, "checkpoint")
        object.__setattr__(self, "updates", integer(self.updates, "updates", LIMIT, 1))
        if self.boundary is not None:
            instance(self.boundary, rankbench.Boundary, "boundary")


@dataclass(frozen=True, slots=True)
class Origin:
    """Serializable source metadata. An archive never needs to reopen the source vault."""

    vault_id: str
    generation: int
    entry: cp.Revision
    updates: int
    boundary: rankbench.Boundary | None

    def __post_init__(self):
        digest(self.vault_id)
        instance(self.entry, cp.Revision, "revision")
        integer(self.generation, "source generation", LIMIT, self.entry.generation)
        integer(self.updates, "updates", LIMIT, 1)
        if self.boundary is not None:
            instance(self.boundary, rankbench.Boundary, "boundary")

    @classmethod
    def capture(cls, start):
        point = instance(start, Restart, "restart").point
        return cls(point.vault.identity.hex(), point.generation, point.entry, start.updates,
                   start.boundary)

    def as_dict(self):
        value = asdict(self)
        value["entry"]["nonce"] = self.entry.nonce.hex()
        return value

    @classmethod
    def from_record(cls, value):
        item = instance(value, dict, "restart").copy()
        entry = instance(item["entry"], dict, "revision").copy()
        entry["nonce"] = bytes.fromhex(entry["nonce"])
        item["entry"] = cp.Revision(**entry)
        if item["boundary"] is not None:
            item["boundary"] = rankbench.Boundary(**item["boundary"])
        return cls(**item)


@dataclass(frozen=True, slots=True)
class Protocol:
    """Pairs run sequentially in alternating order, each in two fresh independent vaults."""

    pairs: int = 1
    warmups: int = 0
    first: str = "baseline"
    epoch: int = 1
    processes: int = 1024
    updates: int = 1 << 20
    checkpoint_bytes: int = 8 << 30
    report_bytes: int = 64 << 20
    arrays: int = 256 << 20
    partitions: int | None = None
    samples: int = 4

    def __post_init__(self):
        for name, low, high in (
            ("pairs", 1, 64), ("warmups", 0, 16), ("epoch", 1, LIMIT),
            ("processes", 1, 65536), ("updates", 0, 1 << 28),
            ("checkpoint_bytes", 1, 1 << 50), ("report_bytes", 1, MAX_REPORT),
            ("arrays", 1, 1 << 32), ("samples", 0, 64),
        ):
            value = integer(getattr(self, name), name, high, low)
            object.__setattr__(self, name, value)
        object.__setattr__(self, "first", SIDES[choice(self.first, SIDES, "first side")])
        if self.partitions is not None:
            count = integer(self.partitions, "comparison partitions", MAX_RANKS, 1)
            object.__setattr__(self, "partitions", count)

    @property
    def rounds(self):
        return self.pairs + self.warmups

    def schedule(self, phases):
        """Yield all launch slots in execution order, with distinct epochs even for warmups."""
        size = integer(phases, "phase count", MAX_PHASES, 1)
        epoch = integer(self.epoch, "initial epoch", LIMIT - 2 * self.rounds * size + 1, 1)
        first = SIDES.index(self.first)
        for index in range(self.rounds):
            for position in range(2):
                side = SIDES[(first + index + position) % 2]
                yield Slot(index, side, position, index < self.warmups, epoch)
                epoch += size


@dataclass(frozen=True, slots=True)
class Slot:
    """The first phase of this experiment starts at epoch."""

    index: int
    side: str
    position: int
    warmup: bool
    epoch: int

    @property
    def name(self):
        return f"{self.index:03d}-{self.side}"

    @property
    def optimized(self):
        return self.side == SIDES[1]


@dataclass(frozen=True, slots=True)
class Publication:
    """Upper bound on a single stored revision in one independent execution."""

    number: int
    generation: int
    updates: int
    label: str
    ranks: int
    logical: int
    manifest: int
    maximum: int

    @classmethod
    def existing(cls, source):
        entry = source.entry
        return cls(entry.number, entry.generation, source.updates, entry.label, entry.ranks,
                   entry.logical, entry.manifest_bytes, entry.bytes)

    def check(self, entry):
        if (entry.number != self.number or entry.generation != self.generation
                or entry.label != self.label or entry.kind != "sparse"
                or entry.ranks != self.ranks or entry.logical != self.logical
                or entry.manifest_bytes != self.manifest or entry.bytes > self.maximum):
            raise ValueError("checkpoint publication outside its planned storage envelope")


@dataclass(frozen=True, slots=True)
class Envelope:
    """Required resources for both sides of all requested pairs."""

    processes: int
    updates: int
    groups: int
    slots: tuple[Slot, ...]
    baseline: tuple[Publication, ...]
    proposed: tuple[Publication, ...]

    @property
    def checkpoint_bytes(self):
        return (len(self.slots) // 2) * sum(
            revision.maximum
            for branch in (self.baseline, self.proposed)
            for revision in branch
        )

    def branch(self, slot):
        return self.proposed if slot.optimized else self.baseline

    def retention(self, slot):
        items = self.branch(slot)
        return cp.Retention(len(items), sum(entry.maximum for entry in items))

    def as_dict(self):
        return {**asdict(self), "checkpoint_bytes": self.checkpoint_bytes}

    def admit(self, protocol):
        for name in ("processes", "updates", "checkpoint_bytes"):
            needed = getattr(self, name)
            if needed > getattr(protocol, name):
                raise ValueError(f"paired runs require {needed} {name}, exceeding the protocol")
