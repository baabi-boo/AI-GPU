# SPDX-License-Identifier: Apache-2.0
"""State schema, checkpoint identity and relationships among model, gradient and master layouts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import json
from types import MappingProxyType

import numpy as np

from aigpu_drm.tensor import Packing, Scalar

from .._util import instance, integer
from ..managed import Field, Placement
from ..replicated.buckets import scalar_dtype
from .progress import Clock
from .rules import LAMB, Parameters, Scale, real, resolve


_SUPPORTED = (Scalar.F32, Scalar.F16, Scalar.BF16, Scalar.E4M3FN, Scalar.E5M2)
PACKING = Packing(seal=True, mapped=False)
CONTROL = "control"


@dataclass(frozen=True, slots=True)
class Storage:
    """Rank-private logical sizes and page-rounded storage for a newly published step."""

    parameters: int
    gradients: int
    slots: int
    parameters_storage: int
    slots_storage: int
    working: int

    @property
    def output_storage(self):
        return self.parameters_storage + self.slots_storage


def master_placement(placement):
    values = {}
    for name, field in placement.items():
        if field.scalar not in _SUPPORTED:
            raise TypeError(f"parameter {name} must use a supported floating point format")
        # Require a numeric dtype to exist on every worker, even if
        # its local piece is empty. BF16 uses portable uint16 bits.
        scalar_dtype(field.scalar)
        values[name] = Field(Scalar.F32, field.mapping, field.single)
    return Placement(values)


def _rules(placement, groups, accumulation, scale, clip, ema):
    # This identity is world-size independent. A checkpoint can move
    # across both mesh and bucket boundaries with the same math.
    model = []
    for name, field in placement.items():
        model.append((name, field.shape, field.scalar.value, groups[name]._record()))
    record = {"version": 1, "fields": model, "accumulation": accumulation, "scale": asdict(scale),
              "clip": clip, "ema": ema}
    return json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _fields(index, group, accumulation, ema):
    names = ["master", *group.method.slots]
    if accumulation > 1:
        names.append("pending")
    if ema is not None:
        names.append("average")
    return MappingProxyType({name: f"{name}_{index:04d}" for name in names})


@dataclass(frozen=True, slots=True, init=False)
class Layout:
    """Portable optimizer state. Slots retain the model's ownership boxes but always use FP32."""

    placement: Placement
    master: Placement
    storage: Placement
    parameters: Mapping[str, Parameters]
    accumulation: int
    scale: Scale
    clip: float | None
    ema: float | None
    slots: Mapping[str, Mapping[str, str]]
    definition: bytes
    layers: tuple[str, ...]

    def __init__(self, placement, parameters, accumulation, scale, clip, ema):
        model = instance(placement, Placement, "placement")
        master = master_placement(model)
        groups = resolve(model, parameters)
        count = integer(accumulation, "accumulation", 1 << 20, 1)
        if type(scale) is not Scale:
            raise TypeError("expected a Scale")
        threshold = None if clip is None else real(clip, "clip", maximum=1e45, positive=True)
        if ema is not None:
            ema = real(ema, "ema", 1)
            if ema >= 1:
                raise ValueError("ema must be less than one")
        definition = _rules(model, groups, count, scale, threshold, ema)
        size = len(definition) + len(Clock.initial(scale)._encode())
        fields = {CONTROL: Field.owner((size,), Scalar.U8, model.size)}
        roles = {}
        layers = []
        for index, name in enumerate(model):
            role = _fields(index, groups[name], count, ema)
            roles[name] = role
            fields.update({key: master[name] for key in role.values()})
            if type(groups[name].method) is LAMB:
                layers.append(name)
        object.__setattr__(self, "placement", model)
        object.__setattr__(self, "master", master)
        object.__setattr__(self, "storage", Placement(fields))
        object.__setattr__(self, "slots", MappingProxyType(roles))
        object.__setattr__(self, "parameters", groups)
        object.__setattr__(self, "accumulation", count)
        object.__setattr__(self, "scale", scale)
        object.__setattr__(self, "clip", threshold)
        object.__setattr__(self, "ema", ema)
        object.__setattr__(self, "definition", definition)
        object.__setattr__(self, "layers", tuple(layers))

    def control(self, clock):
        return np.frombuffer(self.definition + clock._encode(), dtype=np.uint8)

    def read(self, tx, fields):
        """Read the single saved clock, verifying portable policy at its owner."""
        payload = b""
        if tx.rank == 0:
            data = fields[CONTROL].tobytes()
            if not data.startswith(self.definition):
                raise ValueError("checkpoint contains a different optimizer configuration")
            payload = data[len(self.definition):]
            tx.admit_root(len(payload))
        raw = tx.root(0, payload)
        return Clock._decode(raw, self.scale, self.accumulation)

    def select(self, values, role):
        """Return only present, nonempty fields for the chosen slot."""
        result = {}
        for name, roles in self.slots.items():
            if role in roles and roles[role] in values:
                result[name] = values[roles[role]]
        return result

    def initialize(self, rank, masters):
        slots = {}
        for name, master in masters.items():
            for role, key in self.slots[name].items():
                slots[key] = master if role in ("master", "average") else np.zeros_like(master)
        if rank == 0:
            slots[CONTROL] = self.control(Clock.initial(self.scale))
        return slots

    def validate(self, fields, clock):
        """Validate finite slots and known optimizer invariants after restoring an image."""
        for name, master in self.select(fields, "master").items():
            slots = self.slots[name]
            for role, key in slots.items():
                value = fields[key]
                if not np.all(np.isfinite(value)):
                    raise ValueError(f"non-finite {role} of {name}")
                if role in ("second", "maximum") and np.any(value < 0):
                    raise ValueError(f"negative {role} of {name}")
                if role == "pending":
                    if clock.pending == 0 and np.any(value):
                        raise ValueError(f"unexpected gradient residue for {name}")
                elif clock.updates == 0:
                    if role == "average":
                        if not np.array_equal(value, master):
                            raise ValueError(f"unexpected initial average for {name}")
                    elif role != "master" and np.any(value):
                        raise ValueError(f"unexpected initial {role} for {name}")
            if "maximum" in slots and np.any(fields[slots["maximum"]] < fields[slots["second"]]):
                raise ValueError(f"invalid AMSGrad maximum for {name}")


def unpack(fields):
    return {key: value if key == CONTROL else value.view(np.float32) for key, value in fields.items()}
