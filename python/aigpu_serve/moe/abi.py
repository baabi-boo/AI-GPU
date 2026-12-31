# SPDX-License-Identifier: Apache-2.0
"""Private ctypes declarations for sw/libs/aigpu_moe/experts/native.h."""

from __future__ import annotations

import ctypes as ct
from dataclasses import asdict, dataclass
from math import prod

import numpy as np

from ..errors import (Conflict, InvalidModel, InvalidRequest, NumericalError, ResourceLimit,
                      ServingError, StateError, array, check, state)
from .shape import (ACTIVATIONS, GROUPING, NORMALIZATION, PRIORITY, SCORING, Operation, scalar)


class ExpertFailure(ServingError):
    code = "native_expert_error"


class Shape(ct.Structure):
    _fields_ = [(key, ct.c_uint32) for key in (
        "tokens", "experts", "top", "input_width", "hidden_width", "output_width",
        "groups", "selected_groups", "capacity", "alignment", "scoring", "grouping",
        "normalize", "priority", "activation", "flags"
    )] + [("scale", ct.c_float), ("clip", ct.c_float)]

    @classmethod
    def build(cls, op):
        network = op.network
        g = network.gate
        return cls(op.tokens, g.experts, g.top, network.inputs, network.intermediate, network.outputs,
                   g.groups, g.selected_groups, g.capacity, g.alignment, SCORING.index(g.scoring),
                   GROUPING.index(g.grouping), NORMALIZATION.index(g.normalize),
                   PRIORITY.index(g.priority), ACTIVATIONS.index(network.activation), op.flags,
                   g.scale, network.clip)


_SOURCES = ("input", "logits", "correction", "gate", "up", "down",
            "gate_bias", "up_bias", "down_bias", "residual")


class Sizes(ct.Structure):
    _fields_ = [(key + "_elements", ct.c_uint64) for key in _SOURCES] + [
        (key, ct.c_uint64) for key in ("enabled_bytes", "output_elements", "assignments",
                                      "packed_rows", "arena_bytes", "routing_bytes",
                                      "workspace_bytes", "device_bytes")
    ]

    def validate(self, op):
        inputs = op.inputs()
        for key in _SOURCES:
            expected = prod(inputs[key]) if key in inputs else 0
            state(getattr(self, key + "_elements") == expected, f"incorrect native {key} size")
        state(self.enabled_bytes == (op.tokens if op.mask else 0), "incorrect enabled mask size")
        state(self.output_elements == prod(op.outputs()["y"]), "incorrect expert output size")
        state(self.assignments == op.assignments and self.packed_rows == op.rows,
              "expert routing bounds disagree")
        state(min(self.arena_bytes, self.routing_bytes, self.workspace_bytes) > 0,
              "missing native expert workspace")
        total = self.arena_bytes + self.routing_bytes + self.workspace_bytes + self.enabled_bytes
        state(self.device_bytes == total, "native footprint mismatch")


_F = ct.POINTER(ct.c_float)
_U = ct.POINTER(ct.c_uint32)
_B = ct.POINTER(ct.c_uint8)


class Arrays(ct.Structure):
    _fields_ = [(key, _F) for key in _SOURCES] + [
        ("enabled", _B), ("y", _F), ("indices", _U), ("weights", _F), ("counts", _U)
    ]


@dataclass(frozen=True, slots=True)
class Requirements:
    operation: Operation
    arena_bytes: int
    routing_bytes: int
    workspace_bytes: int
    device_bytes: int
    on_device: bool

    @property
    def host_bytes(self):
        # Bound the arrays, unpublished Y and host route map. On CPU we
        # also allocate the gated MLP workspace. For a device invocation
        # reserve an additional arena for tensor conversions.
        scratch = self.arena_bytes if self.on_device else self.workspace_bytes
        return self.operation.host_bytes + self.routing_bytes + scratch + (
            4 * self.operation.tokens * self.operation.network.outputs)

    def as_record(self):
        result = asdict(self)
        result["operation"] = self.operation.as_record()
        result["host_bytes"] = self.host_bytes
        return result


class Packet:
    """Pin all host buffers until the synchronous ABI invocation returns."""

    def __init__(self, operation, data):
        expected = operation.inputs()
        check(data.keys() == expected.keys(), "unexpected or missing gated expert inputs")
        # Validate every array before materializing any strided view.
        for key, shape in expected.items():
            array(data[key], shape, key, exact_dtype=scalar(key), finite=False)
        self.sources = {key: np.require(value, requirements=("C", "A", "E"))
                        for key, value in data.items()}
        if operation.mask:
            check(self.sources["enabled"].max() <= 1, "expected a binary expert mask")
        self.results = {key: np.empty(shape, dtype=scalar(key))
                        for key, shape in operation.outputs().items()}
        self.arrays = Arrays()
        for key, kind in Arrays._fields_:
            value = self.sources.get(key, self.results.get(key))
            if value is not None:
                setattr(self.arrays, key, value.ctypes.data_as(kind))


class Interface:
    def __init__(self, library):
        state(ct.sizeof(Shape) == 72 and Shape.scale.offset == 64, "unexpected expert shape ABI")
        state(ct.sizeof(Sizes) == 144 and Sizes.device_bytes.offset == 136, "unexpected expert size ABI")
        state(ct.sizeof(Arrays) == 15 * ct.sizeof(ct.c_void_p), "unexpected expert pointer ABI")
        self.lib = library
        arguments = [ct.POINTER(Shape), ct.POINTER(Arrays)]
        signature = {
            "requirements": [ct.POINTER(Shape), ct.POINTER(Sizes)],
            "host": arguments + [ct.c_uint32],
            "run": [ct.c_void_p] + arguments,
        }
        for name, args in signature.items():
            try:
                method = getattr(self.lib, "aigpu_moe_" + name)
            except AttributeError as exc:
                raise InvalidModel("native module lacks routed expert support") from exc
            method.argtypes = args
            method.restype = ct.c_int32

    def check(self, code):
        if code == 0:
            return
        error = {1: InvalidRequest, 2: ResourceLimit, 3: InvalidModel, 4: Conflict,
                 5: ExpertFailure, 6: NumericalError, 7: StateError}.get(code, ExpertFailure)
        raw = self.lib.aigpu_flash_error()
        message = raw.decode("utf-8", "replace") if raw else "native error"
        raise error(f"aigpu_moe status {code}: {message}")

    def requirements(self, op, on_device):
        shape = Shape.build(op)
        sizes = Sizes()
        self.check(self.lib.aigpu_moe_requirements(ct.byref(shape), ct.byref(sizes)))
        sizes.validate(op)
        return Requirements(op, sizes.arena_bytes, sizes.routing_bytes, sizes.workspace_bytes,
                            sizes.device_bytes, on_device)

    def dispatch(self, operation, packet, *, handle, workers):
        shape = Shape.build(operation)
        shape_ref, arrays_ref = ct.byref(shape), ct.byref(packet.arrays)
        if handle is None:
            code = self.lib.aigpu_moe_host(shape_ref, arrays_ref, workers)
        else:
            state(handle.value, "missing device session")
            code = self.lib.aigpu_moe_run(handle, shape_ref, arrays_ref)
        self.check(code)
