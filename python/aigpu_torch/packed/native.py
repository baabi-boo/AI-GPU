# SPDX-License-Identifier: Apache-2.0
"""Packed matrix launch packets. No Python-side dequantization in either pass."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass

import torch

from ..kernels.execution import (
    Bytes, Floats, Schedule, U32, U64, check, pointer, require,
)
from ..kernels.operators import _Config, _KEYS, _mask
from ..kernels.session import Footprint
from .operands import Geometry, Representation, SOURCES, representation, slices


class _Type(ct.Structure):
    _fields_ = [("format", U32), ("flags", U32)]


class _Shape(ct.Structure):
    _fields_ = [("op", _Config), ("batches", U32), ("shared", U32),
                ("types", _Type * len(SOURCES))]


class _Sizes(ct.Structure):
    _fields_ = [(name, U64 * len(SOURCES)) for name in ("data_bytes", "scale_bytes", "multipliers")]
    _fields_ += [("derivatives", U64 * len(_KEYS))]
    _fields_ += [(name, U64) for name in (
        "result", "scratch_bytes", "reduction_bytes", "device_bytes", "staging_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = [
        ("data", ct.c_void_p * len(SOURCES)),
        ("scales", Bytes * len(SOURCES)),
        ("multipliers", Floats * len(SOURCES)),
        ("derivatives", Floats * len(_KEYS)),
        ("result", Floats),
    ]


@dataclass(slots=True)
class _Copy:
    data: torch.Tensor
    scales: torch.Tensor | None = None
    multipliers: torch.Tensor | None = None

    @classmethod
    def stage(cls, port, value, layout):
        if layout is None:
            return cls(port.stage(value))
        require(representation(value) == layout, "packed input representation changed")
        parts = slices(value)
        # Stack even a single slice. This both resolves the negative view
        # bit and isolates every byte tensor the C library will borrow.
        data = torch.stack(tuple(p.payload for p in parts)).contiguous()
        scales = None
        if parts[0].scales is not None:
            scales = torch.stack(tuple(p.scales for p in parts)).contiguous()
        factors = torch.tensor(tuple(p.scale for p in parts), device="cpu", dtype=torch.float32)
        return cls(data, scales, factors)

    def attach(self, packet, sizes, i):
        require(self.data.nbytes == sizes.data_bytes[i]
                and (self.scales.nbytes if self.scales is not None else 0) == sizes.scale_bytes[i]
                and (self.multipliers.numel() if self.multipliers is not None else 0) == sizes.multipliers[i],
                "packed input volume changed before submission")
        kind = Floats if self.multipliers is None else Bytes
        packet.data[i] = ct.cast(pointer(self.data, kind), ct.c_void_p)
        packet.scales[i] = pointer(self.scales, Bytes)
        packet.multipliers[i] = pointer(self.multipliers)


def _deliver(tensor, device, dtype, label):
    if dtype != torch.float32:
        tensor = tensor.to(dtype)
        if not bool(tensor.isfinite().all()):
            raise FloatingPointError(f"packed {label} overflows {dtype}")
    return tensor.to(device)


@dataclass(frozen=True, slots=True)
class Product:
    geometry: Geometry
    packed: dict[str, Representation]
    device: torch.device
    dtype: torch.dtype

    name = "packed.linear"
    outputs = ("output",)

    def _shape(self, gradients):
        shape = _Shape(self.geometry.operator._shape(gradients), self.geometry.count,
                       _mask(self.geometry.shared))
        for key, layout in self.packed.items():
            shape.types[SOURCES.index(key)] = _Type(layout.index, layout.flags)
        return shape

    def _read(self, key):
        if key in self.packed:
            return self.packed[key].volumes(self.geometry.one(key), self.geometry.instances(key))
        return self.geometry.port(key).nbytes, 0, 0

    def _verify(self, sizes, gradients):
        required = self.geometry.operator.supplied
        if gradients:
            required = required | {"upstream"}
        incoming = 0
        for i, name in enumerate(SOURCES):
            volumes = (sizes.data_bytes[i], sizes.scale_bytes[i], sizes.multipliers[i])
            expected = self._read(name) if name in required else (0, 0, 0)
            require(volumes == expected, f"inconsistent packed sizes for {name}")
            incoming += volumes[0] + volumes[1] + 4 * volumes[2]
        leaves = [self.geometry.port(k).elements if k in gradients else 0 for k in _KEYS]
        output = self.geometry.port("output")
        written = output.nbytes + 4 * sum(leaves)
        require(sizes.result == output.elements and list(sizes.derivatives) == leaves
                and sizes.staging_bytes == written, "invalid packed result volume")
        require(sizes.device_bytes >= sizes.scratch_bytes + sizes.reduction_bytes
                + output.nbytes // self.geometry.count, "invalid device workspace")
        return incoming, written

    def prepare(self, context, gradients):
        require(ct.sizeof(_Shape) == 184 and _Shape.types.offset == 88 and ct.sizeof(_Sizes) == 416
                and ct.sizeof(_Arrays) == 48 * ct.sizeof(ct.c_void_p), "packed ABI layout mismatch")
        shape = self._shape(gradients)
        protocol = context.protocol("aigpu_mm", _Shape, _Sizes, _Arrays)
        sizes = protocol.requirements(shape)
        incoming, written = self._verify(sizes, gradients)
        # All result planes have private native publication buffers. The
        # host backend also uses the per-batch writable and reduction span.
        on_device = context.native is not None
        scratch = sizes.staging_bytes + (0 if on_device else sizes.device_bytes)
        memory = Footprint(incoming, written, scratch, sizes.device_bytes if on_device else 0)
        return Schedule(memory, shape, protocol, sizes)

    @torch.no_grad()
    def execute(self, context, plan, source, gradients):
        inputs, upstream, destinations = source
        self.geometry.validate(inputs, self.device)
        values = dict(inputs)
        if gradients:
            self.geometry.check_operand("upstream", upstream, self.device)
            values["upstream"] = upstream
        copies = {}
        packet = _Arrays()
        for key, value in values.items():
            copy = _Copy.stage(self.geometry.port(key), value, self.packed.get(key))
            copies[key] = copy
            copy.attach(packet, plan.extra, SOURCES.index(key))
        output = self.geometry.port("output").allocate()
        packet.result = pointer(output)
        leaves = {}
        for key in gradients:
            target = self.geometry.port(key).allocate()
            packet.derivatives[_KEYS.index(key)] = pointer(target)
            leaves[key] = target
        plan.protocol.run(plan.config, packet)
        if not gradients:
            return _deliver(output, self.device, self.dtype, "projection")
        check(leaves.keys() == destinations.keys(), "incomplete packed pullback")
        return {key: _deliver(value, self.device, destinations[key], key + " gradient")
                for key, value in leaves.items()}
