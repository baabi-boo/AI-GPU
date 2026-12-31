# SPDX-License-Identifier: Apache-2.0
"""Typed spatial jobs for the flat B2 training ABI."""

from __future__ import annotations

import ctypes as ct

from ..kernels.execution import (
    Bytes, Floats, Job, Schedule, U32, U64, check, pointer, require,
)
from ..kernels.session import Footprint
from .window import Field, Triple


def sizes(count, *extras):
    return [
        ("output", Triple), ("indexed", U32), ("elements", U64 * count),
        ("result_elements", U64), ("index_bytes", U64),
        *((name, U64) for name in extras),
        ("workspace_bytes", U64), ("staging_bytes", U64), ("device_bytes", U64),
    ]


def arrays(count):
    return [
        ("inputs", Floats * count), ("upstream", Floats),
        ("enabled", Bytes), ("result", Floats), ("derivatives", Floats * count),
    ]


def flags(*options):
    return sum(1 << i for i, flag in enumerate(options) if flag)


class SpatialJob(Job):
    """One image result, a byte mask and a subset of FP32 derivatives."""

    keys: tuple[str, ...]
    required: int
    target: tuple[int, ...]
    size_type: type[ct.Structure]
    array_type: type[ct.Structure]
    abi_bytes: tuple[int, int, int]

    def select(self, names):
        return flags(*(key in names for key in self.keys))

    def bits(self, gradients):
        check(set(gradients).issubset(self.keys), "unknown spatial derivative")
        optional = self.select(self.inputs) & ~((1 << self.required) - 1)
        return optional, self.select(gradients)

    def config(self, gradients):
        raise NotImplementedError

    def verify(self, config):
        pointers = ct.sizeof(ct.c_void_p)
        require(ct.sizeof(Field) == 96 and pointers == 8
                and (ct.sizeof(config), ct.sizeof(self.size_type), ct.sizeof(self.array_type))
                == self.abi_bytes
                and self.array_type.inputs.offset == 0
                and self.array_type.derivatives.offset + pointers * len(self.keys) == self.abi_bytes[2],
                f"invalid {self.name} ABI declaration")

    def verify_geometry(self, native):
        require(tuple(native.output) == tuple(Triple(*self.target))
                and native.indexed in (0, 1)
                and bool(native.indexed) == bool(native.index_bytes)
                and native.index_bytes <= native.workspace_bytes,
                f"{self.name} native spatial extents or table size differ")

    def host_auxiliary(self, native):
        return 0

    def prepare(self, context, gradients):
        config = self.config(gradients)
        self.verify(config)
        protocol = context.protocol(self.name, type(config), self.size_type, self.array_type)
        native = protocol.requirements(config)
        self.verify_geometry(native)
        counts = [self.inputs[key].elements if key in self.inputs else 0 for key in self.keys]
        require(counts == list(native.elements) and native.result_elements == self.outputs["result"].elements,
                f"{self.name} element counts differ from the library")
        read, write = self.volumes(gradients)
        require(write == native.staging_bytes and read + write + native.workspace_bytes == native.device_bytes,
                f"{self.name} invalid native workspace estimate")
        local = context.native is None
        host = write + (native.workspace_bytes if local else 0) + self.host_auxiliary(native)
        footprint = Footprint(read, write, host, 0 if local else native.device_bytes)
        return Schedule(footprint, config, protocol, native)

    def packet(self, data):
        packet = self.array_type()
        for i, name in enumerate(self.keys):
            packet.inputs[i] = pointer(data.inputs.get(name))
            packet.derivatives[i] = pointer(data.derivatives.get(name))
        packet.upstream = pointer(data.upstream.get("result"))
        packet.enabled = pointer(data.inputs.get("enabled"), Bytes)
        packet.result = pointer(data.outputs["result"])
        return packet

    def invoke(self, context, plan, data):
        packet = self.packet(data)
        plan.protocol.run(plan.config, packet)
