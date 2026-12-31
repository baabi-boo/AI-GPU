# SPDX-License-Identifier: Apache-2.0
"""Native channel-normalization protocol and checked auxiliary destinations."""

from __future__ import annotations

import ctypes as ct
from math import prod

from ..kernels.execution import (
    BinaryPort, Bytes, F32, Floats, Port, U32, U64, pointer, require,
)
from ..vision.native import SpatialJob, flags
from ..vision.window import Triple


MODES = ("batch", "instance", "group", "frozen")
ACTIVATIONS = ("identity", "relu", "silu", "gelu", "gelu_tanh")


class _Shape(ct.Structure):
    _fields_ = [("rank", U32), ("input", Triple)] + [(name, U32) for name in (
        "batches", "channels", "optional", "gradients", "controls",
        "mode", "groups", "activation", "partitions",
    )] + [("epsilon", F32), ("momentum", F32)]


class _Sizes(ct.Structure):
    _fields_ = [("elements", U64 * 6)] + [(name, U64) for name in (
        "result_elements", "records", "reduction_elements", "saved_elements",
        "updated_elements", "partial_bytes", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = [
        ("inputs", Floats * 6), ("upstream", Floats), ("enabled", Bytes),
        ("result", Floats), ("saved_mean", Floats), ("saved_inverse", Floats),
        ("updated_mean", Floats), ("updated_variance", Floats), ("derivatives", Floats * 6),
    ]


def _fixed(shape):
    return Port(shape, differentiable=False)


class ChannelJob(SpatialJob):
    keys = ("x", "weight", "bias", "residual", "mean", "variance")
    required = 1
    name = "aigpu_channel"
    size_type = _Sizes
    array_type = _Arrays
    abi_bytes = (60, 120, 152)

    def __init__(self, spec, image, records, partitions, momentum, save, sources):
        self.spec = spec
        self.image = image
        self.records = records
        self.partitions = partitions
        self.momentum = momentum
        self.save = save
        self.update = "mean" in sources and spec.mode != "frozen"
        image_port = Port(image.native_shape)
        feature = (image.channels,)
        channels = Port(feature)
        population = _fixed(feature) if self.update else channels
        ports = dict(x=image_port, weight=channels, bias=channels, residual=image_port,
                     mean=population, variance=population)
        self.inputs = {key: ports[key] for key in self.keys if key in sources}
        if "enabled" in sources:
            self.inputs["enabled"] = BinaryPort((image.batch, *image.extent))
        self.outputs = {"result": image_port}
        self.extra = {}
        if save:
            self.extra.update(saved_mean=_fixed(records), saved_inverse=_fixed(records))
        if self.update:
            self.extra.update(updated_mean=_fixed(feature), updated_variance=_fixed(feature))

    def config(self, gradients):
        shape = self.image
        spec = self.spec
        controls = flags(shape.last, "enabled" in self.inputs, self.save, spec.rms)
        return _Shape(len(shape.extent), Triple(*shape.extent), shape.batch, shape.channels,
                      *self.bits(gradients), controls, MODES.index(spec.mode), spec.groups or 0,
                      ACTIVATIONS.index(spec.activation), self.partitions, spec.eps, self.momentum)

    def verify_geometry(self, native):
        records = prod(self.records)
        require(native.records == records
                and native.reduction_elements * records == self.inputs["x"].elements
                and native.saved_elements == (records if self.save else 0)
                and native.updated_elements == (self.image.channels if self.update else 0)
                and native.partial_bytes <= native.workspace_bytes,
                "native normalization statistic sizes differ from the requested geometry")

    def volumes(self, gradients):
        read, write = super().volumes(gradients)
        return read, write + sum(p.nbytes for p in self.extra.values())

    def packet(self, data):
        packet = super().packet(data)
        for key, port in self.extra.items():
            # Every native replay computes the same outputs. These tensors
            # are separate from the differentiable output and carry no seeds.
            destination = port.allocate()
            data.extra[key] = destination
            setattr(packet, key, pointer(destination))
        return packet
