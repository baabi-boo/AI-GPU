# SPDX-License-Identifier: Apache-2.0
"""Immutable model/master tensors, optimizer slots and exact resume metadata."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from types import MappingProxyType
from typing import Mapping, TYPE_CHECKING

import numpy as np

from ..ir import Graph, Input, InvalidIR, Tensor
from ..ir.codec import decode_json, encode_json
from ..ir.types import MAX_ADDRESS, integer
from .clock import Clock

if TYPE_CHECKING:
    from .program import Program


FORMAT = "aigpu.training.state.v1"


def bind(mapping, types, role):
    if not isinstance(mapping, Mapping) or set(mapping) != set(types):
        raise InvalidIR(f"{role} names must match the program")
    result = dict(mapping)
    for name, spec in types.items():
        if type(result[name]) is not Tensor or result[name].type != spec:
            raise InvalidIR(f"{role} {name} must have type {spec}")
    return result


def signature(program: Program):
    inputs = tuple(Input(cell.read, cell.type) for cell in program.cells)
    return Graph("optimizer_state", inputs, (), (), tuple(v.name for v in inputs))


def _validate(values, grouped, clock):
    """Ensure persisted values can safely become the old side of a future update."""
    for name, slots in grouped.items():
        for role, key in slots.items():
            array = values[key].array()
            if not np.isfinite(array).all():
                raise InvalidIR(f"{name}: nonfinite {role} tensor in training state")
            if role in ("square", "maximum", "row_square", "column_square") and np.any(array < 0):
                raise InvalidIR(f"{name}: negative second moment")
            if role == "pending" and not clock.pending and np.any(array != 0):
                raise InvalidIR(f"{name}: nonzero accumulator outside a window")
            if role not in ("parameter", "master", "pending") and not clock.steps and np.any(array != 0):
                raise InvalidIR(f"{name}: nonzero optimizer slot before the first update")
        if "master" in slots:
            model = values[slots["parameter"]]
            master = values[slots["master"]]
            if model != Tensor.from_array(master.array(), model.type):
                raise InvalidIR(f"{name}: stored weight differs from the narrowed master")
        if "maximum" in slots:
            if np.any(values[slots["maximum"]].array() < values[slots["square"]].array()):
                raise InvalidIR(f"{name}: AMSGrad maximum lies below the second moment")


@dataclass(frozen=True, slots=True, init=False)
class State:
    program_sha256: str
    clock: Clock
    values: Mapping[str, Tensor]
    parameters: Mapping[str, Tensor]
    slots: Mapping[str, Mapping[str, Tensor]]
    digest: str

    def __init__(self, program: Program, clock: Clock, values):
        from .program import Program
        if type(program) is not Program or type(clock) is not Clock:
            raise InvalidIR("state requires a checked training program and clock")
        clock.check(program.recipe)
        typed = bind(values, program.state_types, "state")
        grouped = {name: {} for name in program.recipe.parameters}
        for cell in program.cells:
            grouped[cell.parameter][cell.role] = cell.read
        _validate(typed, grouped, clock)
        slots = {}
        for name, ports in grouped.items():
            slots[name] = MappingProxyType({k: typed[v] for k, v in ports.items()})
        params = {name: port["parameter"] for name, port in slots.items()}
        records = {k: tensor.digest() for k, tensor in typed.items()}
        identity = {"format": FORMAT, "program": program.digest, "clock": clock.describe(),
                    "values": records}
        digest = hashlib.sha256(encode_json(identity)).hexdigest()
        object.__setattr__(self, "program_sha256", program.digest)
        object.__setattr__(self, "clock", clock)
        object.__setattr__(self, "values", MappingProxyType(typed))
        object.__setattr__(self, "parameters", MappingProxyType(params))
        object.__setattr__(self, "slots", MappingProxyType(slots))
        object.__setattr__(self, "digest", digest)

    @classmethod
    def initial(cls, program: Program, parameters, *, masters=None):
        """Choose explicit FP32 masters for reduced weights, or widen their stored initial values."""
        supplied = bind(parameters, program.parameter_types, "parameter")
        if masters is None:
            exact = {}
        else:
            needed = {cell.parameter: cell.type for cell in program.cells if cell.role == "master"}
            exact = bind(masters, needed, "master")
        values = {}
        for cell in program.cells:
            model = supplied[cell.parameter]
            if cell.role == "parameter":
                value = model
            elif cell.role == "master":
                value = exact.get(cell.parameter)
                if value is None:
                    value = Tensor.from_array(model.array(), cell.type)
            else:
                value = Tensor.splat(cell.type, 0.)
            values[cell.read] = value
        return cls(program, Clock.initial(program.recipe), values)

    @property
    def nbytes(self):
        return sum(v.type.nbytes for v in self.values.values())

    def describe(self):
        return {
            "program_sha256": self.program_sha256, "state_sha256": self.digest,
            "clock": self.clock.describe(), "state_bytes": self.nbytes,
            "parameters": {key: value.digest() for key, value in self.parameters.items()},
        }

    def _metadata(self):
        return {"format": FORMAT, "program_sha256": self.program_sha256,
                "clock": encode_json(self.clock.describe()).decode("ascii"),
                "state_sha256": self.digest}

    def write(self, directory, *, max_shard_bytes=2 << 30):
        """Atomically publish a new sharded directory including accumulation and scaler state."""
        from ..frontend import write_checkpoint
        return write_checkpoint(directory, self.values, metadata=self._metadata(),
                                max_shard_bytes=max_shard_bytes)

    @classmethod
    def read(cls, program: Program, path, *, expected_sha256=None, max_bytes=256 << 20):
        """Validate common and per-shard metadata, exact tensor inventory and state identity."""
        from aigpu_sdk.weights import open_weights
        from ..frontend.weights import load_bindings

        integer(max_bytes, "state checkpoint byte limit", 1, MAX_ADDRESS)
        if program.state_bytes > max_bytes:
            raise InvalidIR("state checkpoint exceeds read budget")
        with open_weights(path) as archive:
            metadata = dict(archive.metadata)
            if (set(metadata) != {"format", "program_sha256", "clock", "state_sha256"}
                    or metadata["format"] != FORMAT):
                raise InvalidIR("not a complete training state checkpoint")
            if metadata["program_sha256"] != program.digest:
                raise InvalidIR("checkpoint belongs to another training program")
            digest = metadata["state_sha256"]
            if expected_sha256 is not None and digest != expected_sha256:
                raise InvalidIR("checkpoint differs from the pinned state digest")
            clock = Clock.parse(decode_json(metadata["clock"], limit=2048), program.recipe)
            for key in archive:
                if dict(archive.shard_metadata(key)) != metadata:
                    raise InvalidIR("checkpoint shards disagree on training metadata")
            values = load_bindings(signature(program), archive, exact=True, max_bytes=max_bytes)
        result = cls(program, clock, values)
        if metadata != result._metadata():
            raise InvalidIR("training state differs from the recorded identity")
        return result
