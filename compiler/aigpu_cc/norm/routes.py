# SPDX-License-Identifier: Apache-2.0
"""Bidirectional maps between logical features, physical bytes and CTA owners."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping

from ..ir import InvalidIR, TensorType
from ..ir.types import MAX_ADDRESS, integer
from ..tile.block import LANES
from ..tile.trace import Operand
from .planner import Program
from .schedule import Cell, Group, Task
from .signature import Algorithm, Output, Problem


def roles(p: Problem):
    """The role vector preserves repeated operands and optional slots."""
    return ((Operand.INPUT, Operand.RESIDUAL)[:p.first_parameter]
            + (Operand.WEIGHT, Operand.BIAS)[:p.affine]
            + (Operand.SCALE, Operand.ZERO)[:len(p.quantizers)])


@dataclass(frozen=True, slots=True)
class Addresses:
    inputs: tuple[int, ...]
    result: int

    def verify(self, program: Program):
        p = program.problem
        if type(self.inputs) is not tuple or len(self.inputs) != len(p.inputs):
            raise InvalidIR("normalization base count mismatch")
        bound = {}
        for name, spec, offset in zip((*p.operation.inputs, p.operation.name),
                                      (*p.inputs, p.operation.type), (*self.inputs, self.result)):
            integer(offset, f"base of {name}", 0, MAX_ADDRESS-spec.nbytes+1)
            if offset % spec.dtype.bytes:
                raise InvalidIR(f"misaligned normalization operand {name}")
            if bound.setdefault(name, offset) != offset:
                raise InvalidIR(f"inconsistent repeated operand {name}")
        return self

    @classmethod
    def bind(cls, program: Program, addresses: Mapping[str, int]):
        p = program.problem
        if not isinstance(addresses, Mapping):
            raise InvalidIR("expected named normalization addresses")
        try:
            values = tuple(addresses[k] for k in p.operation.inputs)
            output = addresses[p.operation.name]
        except KeyError as exc:
            raise InvalidIR(f"missing normalization address for {exc.args[0]}") from exc
        return cls(values, output).verify(program)

    @classmethod
    def dense(cls, program: Program):
        p = program.problem
        cursor = 0
        addresses = {}
        for name, spec in zip((*p.operation.inputs, p.operation.name), (*p.inputs, p.operation.type)):
            if name in addresses:
                continue
            addresses[name] = cursor
            cursor = (cursor+spec.nbytes+63) & -64
        return cls.bind(program, addresses)


def unravel(shape, index):
    point = []
    for extent in reversed(shape):
        index, coord = divmod(index, extent)
        point.append(coord)
    return tuple(reversed(point))


def operand_byte(p: Problem, slot: int, row: int, feature: int):
    """Translate an operand sample, including broadcast residuals and zero points."""
    spec = p.inputs[slot]
    point = unravel(p.prefix, row)+unravel(p.suffix, feature)
    if p.output is Output.FIXED and slot == p.first_scale:
        group = point[-1]//p.blocks.format.group
        return spec.byte_offset((*point[:-1], group))
    origin = len(point)-spec.rank
    coords = tuple(coord if size != 1 else 0
                   for size, coord in zip(spec.shape, point[origin:]))
    return spec.byte_offset(coords)


@dataclass(frozen=True, slots=True)
class Access:
    name: str
    role: Operand
    byte: int
    size: int


@dataclass(frozen=True, slots=True)
class Field:
    """One contiguous contribution to a physical byte or a whole direct store."""

    byte: int
    size: int
    position: int
    bits: int
    shift: int
    writer: Task

    @property
    def mask(self):
        return ((1 << self.bits)-1) << self.position

    def describe(self):
        return {**asdict(self), "mask": self.mask}


@dataclass(frozen=True, slots=True)
class Route:
    row: int
    feature: int
    point: tuple[int, ...]
    sources: tuple[Access, ...]
    reducer: Task
    worker: Task
    cell: Cell | None
    stores: tuple[Field, ...]
    group: Group | None
    scale_store: Field | None
    scale_reducer: Task | None

    def describe(self):
        return {
            **asdict(self),
            "cell": self.cell.describe() if self.cell else None,
            "stores": [v.describe() for v in self.stores],
            "scale_store": self.scale_store.describe() if self.scale_store else None,
        }


def _stores(program: Program, group: Group, feature: int):
    g = program.grid
    width = g.problem.blocks.format.bits
    first, position = divmod((feature-group.first_feature)*width, 8)
    low = min(width, 8-position)
    task = g.task(group.owner.item+first%LANES)
    yield Field(group.first_byte+first, 1, position, low, 0, task)
    if low < width:
        task = g.task(group.owner.item+(first+1)%LANES)
        yield Field(group.first_byte+first+1, 1, 0, width-low, low, task)


def explain(program: Program, row: int, feature: int, *, bases: Addresses | None = None):
    """Track a rounded feature through every byte store that consumes its bits."""
    if type(program) is not Program:
        raise InvalidIR("expected a normalization program")
    g = program.grid
    p = program.problem
    worker = g.owner(row, feature)
    if bases is None:
        bases = Addresses((0,)*len(p.inputs), 0)
    if type(bases) is not Addresses:
        raise InvalidIR("expected normalization address bases")
    bases.verify(program)
    point = unravel(p.prefix, row)+unravel(p.suffix, feature)
    sources = tuple(Access(name, role, base+operand_byte(p, i, row, feature), spec.dtype.bytes)
                    for i, (name, role, base, spec) in enumerate(zip(p.operation.inputs, roles(p),
                                                                    bases.inputs, p.inputs)))
    team = worker.thread//g.workers
    cell = program.storage.cell(team, feature) if program.storage.stride else None
    reducer = g.owner(row, 0) if p.algorithm is Algorithm.ORDERED else worker
    group = scale_store = scale_reducer = None
    if p.blocks:
        line, column = divmod(feature, p.blocks.length)
        group = g.group(row, line*p.blocks.groups+column//p.blocks.format.group)
        stores = tuple(Field(v.byte+bases.result, v.size, v.position, v.bits, v.shift, v.writer)
                       for v in _stores(program, group, feature))
        if p.bundle:
            address = bases.result+p.bundle.scale_offset+group.scale_index
            scale_store = Field(address, 1, 0, 8, 0, group.owner)
            scale_reducer = g.task(group.owner.item+(feature-group.first_feature)%LANES)
    else:
        spec = p.operation.type
        address = bases.result+spec.byte_offset(point)
        stores = (Field(address, spec.dtype.bytes, 0, spec.dtype.bits, 0, worker),)
    return Route(row, feature, point, sources, reducer, worker, cell, stores, group, scale_store, scale_reducer)


def _logical_index(spec: TensorType, byte: int):
    """Flatten a possibly column-major element into row-major logical order."""
    coords = unravel(spec.physical_shape, byte//spec.dtype.bytes)
    result = 0
    order = spec.storage_order
    for dim, size in enumerate(spec.shape):
        result = result*size+coords[order.index(dim)]
    return result


@dataclass(frozen=True, slots=True)
class Destination:
    """Inverse map for any byte in the result tensor, including both kinds of padding."""

    byte: int
    plane: str
    row: int
    features: tuple[int, ...]
    masks: tuple[int, ...]
    owner: Task

    def describe(self):
        return {**asdict(self), "valid_bits": sum(self.masks)}


def destination(program: Program, byte: int):
    if type(program) is not Program:
        raise InvalidIR("expected a normalization program")
    g = program.grid
    p = program.problem
    spec = p.operation.type
    integer(byte, "normalization output byte", 0, spec.nbytes-1)
    if not p.blocks:
        row, feature = divmod(_logical_index(spec, byte), p.width)
        return Destination(byte, "value", row, (feature,), (255,), g.owner(row, feature))
    blocks = p.blocks
    if p.bundle and byte >= p.bundle.scale_offset:
        row, group_index = divmod(byte-p.bundle.scale_offset, g.groups)
        group = g.group(row, group_index)
        features = tuple(range(group.first_feature, group.first_feature+group.features))
        return Destination(byte, "scale", row, features, (255,), group.owner)
    if byte >= blocks.values.nbytes:
        i = byte-blocks.values.nbytes
        return Destination(byte, "padding", 0, (), (), g.task(i%g.workers))
    line, pos = divmod(byte, blocks.width)
    row, sub = divmod(line, p.lines)
    width = blocks.format.bits
    start = pos*8//width
    end = min(blocks.length, (pos*8+7)//width+1)
    group = g.group(row, sub*blocks.groups+start//blocks.format.group)
    features = tuple(range(sub*blocks.length+start, sub*blocks.length+end))
    fields = tuple(field for f in features for field in _stores(program, group, f) if field.byte == byte)
    return Destination(byte, "value", row, features, tuple(field.mask for field in fields), fields[0].writer)
