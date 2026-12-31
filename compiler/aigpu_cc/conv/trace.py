# SPDX-License-Identifier: Apache-2.0
"""Convolution warp traffic in the physical graph arena, with no im2col buffers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ..ir import InvalidIR
from ..ir.types import MAX_ADDRESS, integer
from ..rv64x.matrix import Role
from ..simt.trace import Counts, WarpTrace
from ..tile.block import ceil_div
from ..tile.locality import CacheModel, aggregate
from ..tile.shared import LINE_BYTES
from ..tile.trace import Direction, Operand, Range, Request
from .schedule import Program


@dataclass(frozen=True, slots=True)
class Addresses:
    """A and B follow matrix role, independently of the TensorIR argument order."""

    a: int
    b: int
    bias: int | None
    result: int

    @classmethod
    def bind(cls, program: Program, addresses: Mapping[str, int]):
        if type(program) is not Program or not isinstance(addresses, Mapping):
            raise InvalidIR("expected an implicit convolution and arena address mapping")
        op = program.problem.operation
        names = op.inputs
        left = program.mapping.left_port
        try:
            result = cls(addresses[names[left]], addresses[names[1-left]],
                         addresses[names[2]] if program.problem.bias else None, addresses[op.name])
        except KeyError as exc:
            raise InvalidIR(f"missing arena address {exc}") from exc
        result.check(program)
        return result

    @classmethod
    def dense(cls, program: Program):
        p = program.problem
        offset = 0
        locations = {}
        for key, spec in zip((*p.operation.inputs, p.operation.name), (*p.inputs, p.operation.type)):
            if key not in locations:
                locations[key] = offset
                offset += ceil_div(spec.nbytes, LINE_BYTES)*LINE_BYTES
        return cls.bind(program, locations)

    def check(self, program):
        p = program.problem
        if (p.bias is None) != (self.bias is None):
            raise InvalidIR("implicit convolution bias address disagrees with its signature")
        bindings = [self.a, self.b]
        if program.mapping.left_port:
            bindings.reverse()
        if p.bias:
            bindings.append(self.bias)
        if p.operation.inputs[0] == p.operation.inputs[1] and self.a != self.b:
            raise InvalidIR("one spatial tensor has two base addresses")
        for start, spec in zip((*bindings, self.result), (*p.inputs, p.operation.type), strict=True):
            integer(start, "spatial base address", 0, MAX_ADDRESS-spec.nbytes+1)
            if start % spec.dtype.bytes:
                raise InvalidIR("misaligned spatial base address")
        if program.cost.vector_a and self.a % 4:
            raise InvalidIR("implicit A word needs a four-byte-aligned base")


class _Issue(WarpTrace):
    def __init__(self, program, tile, bases, local):
        self.spatial = program
        super().__init__(program.warp, tile, bases, local)

    def _task(self, item):
        return self.spatial.task(item)

    def _global(self, operand, positions, step, warp):
        left = operand.role is Role.A
        name = Operand.A if left else Operand.B
        base = self.bases.a if left else self.bases.b
        vector = left and self.spatial.cost.vector_a
        size = 4 if vector else self.spatial.grid.kind.input.bytes
        reads = tuple(self.spatial.read(operand.role, self.tile, step, pos) for pos in positions)
        for slot in range(1 if vector else self.spatial.grid.kind.packing):
            offsets = (item.offsets[slot] for item in reads)
            addresses = tuple(base+offset if offset is not None else None for offset in offsets)
            yield Request(self.tile, warp, step, name, Direction.FETCH, size, addresses)


def counts(program: Program):
    if type(program) is not Program:
        raise InvalidIR("expected an implicit convolution program")
    left, right = program.allocation.operands
    pack = program.grid.kind.packing
    groups = left.packed_words*(1 if program.cost.vector_a else pack) + right.packed_words*pack
    outputs = program.grid.tiles*program.grid.rectangle.warps*8
    return Counts(groups//8, outputs if program.problem.bias else 0, outputs,
                  program.warp.selection.best.geometry.local_groups)


def _stream(program, bases, local, tiles):
    for tile in tiles:
        yield from _Issue(program, tile, bases, local).trace()


def _admit(program, bases, local, scope):
    total = counts(program)
    if bases is None:
        bases = Addresses.dense(program)
    if type(bases) is not Addresses:
        raise InvalidIR("expected implicit convolution addresses")
    bases.check(program)
    tiles = total.resolve(program.grid.tiles, scope, local)
    return total, bases, tiles


def requests(program: Program, *, bases: Addresses | None = None, scope: Range = Range(), local=True):
    _, bases, tiles = _admit(program, bases, local, scope)
    return _stream(program, bases, local, tiles)


def analyze(program: Program, *, bases: Addresses | None = None, scope: Range = Range(),
            local=True, model: CacheModel = CacheModel()):
    """Compare the streamed bytes with the exact clipped spatial counts on full traversals."""
    total, bases, tiles = _admit(program, bases, local, scope)
    if type(model) is not CacheModel:
        raise InvalidIR("expected a convolution cache model")
    trace = _stream(program, bases, local, tiles)
    result = aggregate(trace, model, bases, program.grid.traversal, tiles, program.grid.tiles)
    shared = program.warp.selection.best.geometry
    if total.local and local and not result.local:
        raise InvalidIR("missing trace of staged convolution panels")
    result.verify_counts(global_groups=total.global_groups, local_groups=total.local,
                         local_passes=shared.local_passes, local_worst=shared.local_worst,
                         read_bytes=program.cost.global_bytes, write_bytes=program.cost.output_bytes)
    return result
