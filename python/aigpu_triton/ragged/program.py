# SPDX-License-Identifier: Apache-2.0
"""Per-geometry JIT specializations, typed data admission and tile packing."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

import numpy as np

from aigpu_cc import DType, Tensor
from aigpu_cc.ir.codec import encode_json, type_record
from aigpu_cc.ir.tensor import storage_dtype
from aigpu_cc.ir.types import integer
from aigpu_cc.rv64.build import sha256

from ..contracts import ResourceError, require
from ..signature import host_type
from ..tuning import Config
from .layout import Layout, Limits, Shape
from .operations import Kind, Operation, Signature


def _admit(name, amount, limit):
    if amount > limit:
        raise ResourceError(f"{name} needs {amount} bytes, limit {limit}")


def _table(ports, shape):
    return MappingProxyType({p.name: p.flat(shape) for p in ports})


def _types(mapping):
    return {name: type_record(spec) for name, spec in mapping.items()}


@dataclass(frozen=True, slots=True, init=False)
class Program:
    """A checked ragged workload with no data bound and no native side effects."""

    signature: Signature
    layout: Layout

    def __init__(self, shape: Shape, operation: Operation, dtype="fp32", *, limits=Limits(), penalty=128):
        require(type(shape) is Shape and type(limits) is Limits, "expected ragged shape and limits")
        sig = Signature(operation, dtype)
        for name, ports, limit in (("input", sig.inputs, limits.input_bytes),
                                   ("result", sig.outputs, limits.result_bytes)):
            _admit(name, sum(p.flat(shape).nbytes for p in ports), limit)
        layout = Layout(shape, limits=limits, minimum=operation.k or 1, penalty=penalty, staging=sig.staging)
        object.__setattr__(self, "signature", sig)
        object.__setattr__(self, "layout", layout)

    @property
    def shape(self):
        return self.layout.shape

    @property
    def operation(self):
        return self.signature.operation

    @property
    def inputs(self):
        return _table(self.signature.inputs, self.shape)

    @property
    def outputs(self):
        return _table(self.signature.outputs, self.shape)

    @property
    def input_bytes(self):
        return sum(t.nbytes for t in self.inputs.values())

    @property
    def output_bytes(self):
        return sum(t.nbytes for t in self.outputs.values())

    @property
    def peak_staging_bytes(self):
        return max(self.signature.staging.bytes_per_program(t.width)*t.programs for t in self.layout.tiles)

    def tile(self, ordinal):
        integer(ordinal, "tile", 0, len(self.layout.tiles)-1)
        return self.layout.tiles[ordinal]

    def specialize(self, ordinal):
        """Inspect a static kernel without requiring input arrays or running any code."""
        tile = self.tile(ordinal)
        spec = self.signature.arguments(tile)
        kernel = self.operation.kernel
        compilation = kernel.specialize(tile.programs, (), spec).compilation
        require(set(compilation.input_names) <= set(self.inputs) | {"lengths"},
                "a ragged kernel needs an uninitialized output")
        require(set(compilation.output_names) == set(self.outputs), "incomplete ragged output set")
        return compilation

    def config(self, **settings):
        """Use the operation's cooperative backend, optionally tuning physical packet geometry."""
        return Config(backend=self.operation.backend, **settings)

    def bind(self, data, **inputs):
        return Call(self, {"data": data, **inputs})

    def describe(self):
        return {
            "format": "aigpu.ragged.program.v1",
            "operation": self.operation.describe(), "layout": self.layout.describe(),
            "inputs": _types(self.inputs), "outputs": _types(self.outputs),
            "input_bytes": self.input_bytes, "output_bytes": self.output_bytes,
            "peak_staging_bytes": self.peak_staging_bytes,
        }

    def digest(self):
        return sha256(encode_json(self.describe()))


def _raw(tensor):
    return np.frombuffer(tensor.data, dtype=storage_dtype(tensor.type.dtype))


def _finite(name, value):
    """Inspect floating storage in bounded windows, without materializing a BF16 promotion."""
    if not value.type.dtype.floating:
        return
    raw = _raw(value)
    for offset in range(0, value.type.numel, 1 << 16):
        data = raw[offset:offset+(1 << 16)]
        if value.type.dtype is DType.BF16:
            finite = np.all((data & 0x7f80) != 0x7f80)
        else:
            finite = np.all(np.isfinite(data))
        require(finite, f"{name} contains a nonfinite value")


def _tickets(shape, args):
    total = 0
    values = _raw(args["data"])
    tickets = _raw(args["tickets"])
    for row in range(shape.rows):
        part = values[shape.row(row)]
        require(not np.any(part < 0), f"negative mass in row {row}")
        mass = int(part.sum(dtype=np.int64))
        require(mass <= (1 << 31)-1, f"row {row} total exceeds signed 32-bit range")
        ticket = int(tickets[row])
        if mass:
            require(0 <= ticket < mass, f"ticket outside row {row} mass")
        else:
            require(ticket == -1, f"empty distribution in row {row} expects ticket -1")
        total += mass
    return total


def _pack(value, shape, port, tile):
    spec = port.dense(tile)
    source = _raw(value)
    if port.sample:
        out = np.zeros(tile.geometry, dtype=source.dtype)
        for index, row in enumerate(tile.rows):
            out[index, :shape.lengths[row]] = source[shape.row(row)]
    else:
        out = source[list(tile.rows)]
    return Tensor(spec, out.tobytes(order="C"))


@dataclass(frozen=True, slots=True, eq=False, init=False)
class Call:
    """An immutable input snapshot reusable across host, native and measurement runs."""

    program: Program
    inputs: Mapping[str, Tensor] = field(repr=False)
    total_mass: int | None

    def __init__(self, program, arguments):
        require(type(program) is Program and isinstance(arguments, Mapping), "expected a ragged program and inputs")
        supplied = dict(arguments)
        expected = program.inputs
        require(set(supplied) == set(expected), f"expected exactly {sorted(expected)}")
        for name, spec in expected.items():
            obj = supplied[name]
            physical = obj.type if type(obj) is Tensor else host_type(obj)
            require(physical == spec, f"expected {spec} for {name}")
        values = {}
        for name, spec in expected.items():
            item = supplied[name]
            values[name] = item if type(item) is Tensor else Tensor.from_array(item, spec)
            _finite(name, values[name])
        mass = _tickets(program.shape, values) if program.operation.kind is Kind.INVERSE_CDF else None
        object.__setattr__(self, "program", program)
        object.__setattr__(self, "inputs", MappingProxyType(values))
        object.__setattr__(self, "total_mass", mass)

    def arguments(self, ordinal):
        """Pack exactly one launch, preserving the raw floating-point representation."""
        p = self.program
        tile = p.tile(ordinal)
        args = p.signature.arguments(tile)
        for port in p.signature.inputs:
            args[port.name] = _pack(self.inputs[port.name], p.shape, port, tile)
        lengths = np.fromiter((p.shape.lengths[i] for i in tile.rows), dtype="<i4", count=tile.programs)
        args["lengths"] = Tensor.from_array(lengths, args["lengths"])
        return args

    def bind(self, ordinal):
        tile = self.program.tile(ordinal)
        return self.program.operation.kernel.specialize(tile.programs, (), self.arguments(ordinal))

    def describe(self):
        return {
            "program_sha256": self.program.digest(), "total_mass": self.total_mass,
            "inputs": {k: v.digest() for k, v in self.inputs.items()},
        }

    def digest(self):
        return sha256(encode_json(self.describe()))
