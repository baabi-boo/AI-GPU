# SPDX-License-Identifier: Apache-2.0
"""Co-located row counters, owner-private optimizer statistics and single-copy control."""

from __future__ import annotations

from dataclasses import dataclass
import json
import struct

import numpy as np

from aigpu_drm.tensor import Scalar

from .._util import instance, integer
from ..embedding import Table
from ..managed import Field, Placement
from ..shards import Box, ShardMap
from ..training.layout import PACKING
from .rules import FTRL, Policy


_COUNTER = struct.Struct("<Q")
CONTROL = "control"
LIMIT = (1 << 64) - 1


def _definition(table, policy, padding):
    # This record is deliberately independent of the ownership map.
    # A fresh communicator may install a different partition when
    # restoring a checkpoint, but may not silently change its math.
    record = {"version": 1, "name": table.name, "shape": table.field.shape,
              "dtype": table.scalar.value, "padding": padding, "policy": policy._record()}
    return b"SPR1" + json.dumps(record, sort_keys=True, separators=(",", ":"),
                                allow_nan=False).encode("ascii")


def _vectors(table):
    boxes = []
    for rank in range(table.size):
        first, end = table.interval(rank)
        boxes.append(Box((first,), (end - first,)))
    return ShardMap((table.rows,), tuple(boxes))


def _placement(table, policy, length):
    counters = Field(Scalar.U64, _vectors(table))
    master = Field(Scalar.F32, table.field.mapping)
    fields = {CONTROL: Field.owner((length,), Scalar.U8, table.size),
              "master": master, "visits": counters, "last": counters}
    for key in policy.method.slots:
        fields[key] = Field(Scalar.F32, counters.mapping) if policy.rowwise else master
    return Placement(fields)


def _storage(local):
    plan = local.packing(PACKING)
    return plan.storage if plan else 0


@dataclass(frozen=True, slots=True)
class Storage:
    """Owner-local sizes. The two output allocations exclude any still-live previous state."""

    rows: int
    width: int
    weights: int
    slots: int
    weight_storage: int
    slot_storage: int

    @property
    def output_storage(self):
        return self.weight_storage + self.slot_storage

    @property
    def working(self):
        """Host charge for state capture, validation, conversion and staging a new version."""
        return 3 * self.slots + 2 * self.weights

    def proposal(self, touched):
        """Additional allowance for gathered rows, vector indices and FP64 intermediates."""
        count = integer(touched, "accessed rows", self.rows)
        return count * (128 + 160 * self.width)


@dataclass(frozen=True, slots=True, init=False)
class Layout:
    """Immutable, checkpointable sparse table layout with explicit owner intervals."""

    table: Table
    policy: Policy
    padding: int | None
    storage: Placement
    definition: bytes

    def __init__(self, table, policy, padding):
        instance(table, Table, "table")
        if type(policy) is not Policy:
            raise TypeError("expected a sparse Policy")
        if padding is not None:
            padding = integer(padding, "padding", table.rows - 1)
        definition = _definition(table, policy, padding)
        storage = _placement(table, policy, len(definition) + _COUNTER.size)
        object.__setattr__(self, "table", table)
        object.__setattr__(self, "policy", policy)
        object.__setattr__(self, "padding", padding)
        object.__setattr__(self, "definition", definition)
        object.__setattr__(self, "storage", storage)

    @property
    def placement(self):
        return self.table.placement

    def requirements(self, rank):
        first, end = self.table.interval(rank)
        weights = self.table.local(rank)
        slots = self.storage.local(rank)
        return Storage(end - first, self.table.width, weights.logical_bytes, slots.logical_bytes,
                       _storage(weights), _storage(slots))

    def select(self, values, role):
        """Translate a local state slot into the model field name for native conversion."""
        return {self.table.name: values[role]} if role in values else {}

    def control(self, step):
        return np.frombuffer(self.definition + _COUNTER.pack(step), dtype=np.uint8)

    def _read_step(self, tx, values):
        payload = b""
        if tx.rank == 0:
            record = values[CONTROL].tobytes()
            if not record.startswith(self.definition):
                raise ValueError("checkpoint belongs to a different sparse optimizer")
            payload = record[len(self.definition):]
        data = tx.root(0, payload)
        if len(data) != _COUNTER.size:
            raise ValueError("invalid sparse update count")
        return _COUNTER.unpack(data)[0]

    def initialize(self, rank, masters):
        values = {}
        for key, spec in self.storage.local(rank).layouts.items():
            if key == CONTROL:
                values[key] = self.control(0)
            elif key == "master":
                master = masters[self.table.name]
                if type(self.policy.method) is FTRL and np.any(master):
                    raise ValueError("FTRL requires an initially zero table")
                values[key] = master
            else:
                values[key] = np.full(spec.shape, self.policy.initial(key), dtype=spec.scalar.dtype)
        return values

    def unpack(self, values):
        return {key: data.view(self.storage[key].scalar.dtype) for key, data in values.items()}

    def _validate(self, rank, values, step):
        """Validate an owner's slots and return evidence for the global step counter."""
        if "master" not in values:
            return 0, 0
        master = values["master"]
        if not np.all(np.isfinite(master)):
            raise ValueError("non-finite master weights")
        visits, last = values["visits"], values["last"]
        dormant = visits == 0
        if np.any((last == 0) != dormant) or np.any(visits > last) or np.any(last > step):
            raise ValueError("inconsistent row visit history")
        first, end = self.table.interval(rank)
        if self.padding is not None and first <= self.padding < end:
            if not dormant[self.padding - first]:
                raise ValueError("padding row has been updated")
        if type(self.policy.method) is FTRL and np.any(master[dormant]):
            raise ValueError("nonzero dormant FTRL row")
        for name in self.policy.method.slots:
            field = values[name]
            if not np.all(np.isfinite(field)):
                raise ValueError(f"non-finite optimizer field {name}")
            if name in ("second", "maximum", "accumulator"):
                if np.any(field < self.policy.initial(name)):
                    raise ValueError(f"invalid optimizer field {name}")
            if np.any(field[dormant] != self.policy.initial(name)):
                raise ValueError(f"unexpected dormant history in {name}")
        if "maximum" in values and np.any(values["maximum"] < values["second"]):
            raise ValueError("AMSGrad bound is inconsistent")
        # Use Python integers for a bounded count across long histories.
        # A uint64 sum could wrap even for two valid hot rows.
        count = min(LIMIT, sum(int(value) for value in visits))
        return int(last.max()), count

    def restore(self, tx, values):
        step = self._read_step(tx, values)
        local = self._validate(tx.rank, values, step)
        records = tx._gather("history", struct.pack("<QQ", *local))
        if any(len(data) != 16 for data in records):
            raise ValueError("invalid owner history record")
        stats = [struct.unpack("<QQ", data) for data in records]
        if max(last for last, _ in stats) != step or sum(count for _, count in stats) < step:
            raise ValueError("global update counter exceeds the recorded activity")
        return step
