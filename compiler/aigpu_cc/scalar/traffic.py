# SPDX-License-Identifier: Apache-2.0
"""Bounded logical warp requests for register-program inputs, results and spill slots."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ..ir import InvalidIR
from ..ir.types import MAX_ADDRESS, integer
from ..tile.block import Traversal, ceil_div
from ..tile.locality import CacheModel, aggregate
from ..tile.shared import LINE_BYTES
from ..tile.trace import Direction, Operand, Range, Request
from .policy import LANES
from .program import Program


@dataclass(frozen=True, slots=True)
class Addresses:
    """Absolute arena addresses, or offsets from an aligned tensor data arena."""

    inputs: tuple[int, ...]
    result: int

    @classmethod
    def bind(cls, program, addresses):
        if type(program) is not Program or not isinstance(addresses, Mapping):
            raise InvalidIR("expected a scalar program and tensor addresses")
        try:
            inputs = tuple(addresses[name] for name in program.operation.inputs)
            output = addresses[program.operation.name]
        except KeyError as exc:
            raise InvalidIR(f"missing scalar tensor address {exc}") from exc
        bases = cls(inputs, output)
        bases.check(program)
        return bases

    @classmethod
    def dense(cls, program):
        if type(program) is not Program:
            raise InvalidIR("expected a scalar program")
        addresses = {}
        cursor = 0
        op = program.operation
        for name, spec in zip((*op.inputs, op.name), (*program.operands, op.type), strict=True):
            if name not in addresses:
                addresses[name] = cursor
                cursor += ceil_div(spec.nbytes, LINE_BYTES)*LINE_BYTES
        return cls.bind(program, addresses)

    def check(self, program):
        if type(self.inputs) is not tuple or len(self.inputs) != len(program.operands):
            raise InvalidIR("expected one base address per scalar operand")
        known = {}
        node = program.operation
        for key, spec, pointer in zip((*node.inputs, node.name), (*program.operands, node.type),
                                      (*self.inputs, self.result), strict=True):
            integer(pointer, "tensor byte address", 0, MAX_ADDRESS-spec.nbytes+1)
            if pointer % 4:
                raise InvalidIR("unaligned FP32 tensor address")
            if known.setdefault(key, pointer) != pointer:
                raise InvalidIR("conflicting base addresses for a single scalar operand")


def _offset(item, shape, strides):
    # Unravel in logical row-major order, then honor the underlying
    # column layout and any zero-stride axes introduced by broadcasting.
    total = 0
    for extent, stride in zip(reversed(shape), reversed(strides), strict=True):
        item, index = divmod(item, extent)
        total += stride*index
    return total*4


def _groups(program, scope, local):
    if type(program) is not Program or type(scope) is not Range or type(local) is not bool:
        raise InvalidIR("expected a scalar program, warp range and local traffic switch")
    groups = ceil_div(program.items, LANES)
    remaining = groups-scope.first
    count = remaining if scope.count is None else scope.count
    integer(count, "logical warp count", 1, remaining)
    cost = program.allocation.cost
    transfers = cost.traffic if local else cost.loads+1
    total = transfers*count
    if total > scope.limit:
        raise InvalidIR(f"scalar trace requires {total} warp requests, budget is {scope.limit}")
    return range(scope.first, scope.first+count)


def _stream(program, groups, bases, local):
    result = program.operation.type
    strides = tuple(t.broadcast_strides(result.shape) for t in program.operands)
    for ordinal in groups:
        start = ordinal*LANES
        active = range(start, min(start+LANES, program.items))
        warp = start % program.block // LANES
        mask = (None,)*(LANES-len(active))
        pointers = {}
        for index, action in enumerate(program.allocation.actions):
            if action.kind == "load":
                key = action.value
                if key not in pointers:
                    base = bases.inputs[key]
                    offsets = (_offset(i, result.shape, strides[key]) for i in active)
                    pointers[key] = tuple(base+byte for byte in offsets)+mask
                yield Request(ordinal, warp, index, Operand.INPUT, Direction.FETCH, 4, pointers[key])
            elif action.kind == "write":
                target = tuple(bases.result+_offset(i, result.shape, result.strides) for i in active)
                yield Request(ordinal, warp, index, Operand.RESULT, Direction.WRITE, 4, target+mask)
            elif action.slot is not None and local:
                offsets = tuple(program.scratch.offset(i % program.block, action.slot) for i in active)
                mode = Direction.FILL if action.kind == "spill" else Direction.READ
                yield Request(ordinal, warp, index, Operand.EXCHANGE, mode, 4, offsets+mask)


def _admit(program, bases, scope, local):
    groups = _groups(program, scope, local)
    if bases is None:
        bases = Addresses.dense(program)
    if type(bases) is not Addresses:
        raise InvalidIR("expected scalar tensor addresses")
    bases.check(program)
    return groups, bases


def requests(program, *, bases=None, scope=Range(), local=True):
    """Stream one entry per executed memory instruction per logical group of eight items."""
    groups, bases = _admit(program, bases, scope, local)
    return _stream(program, groups, bases, local)


def analyze(program, *, bases=None, scope=Range(), local=True, model=CacheModel()):
    """Estimate cache and LMEM service in warp order. Include partially active tail lanes."""
    groups, bases = _admit(program, bases, scope, local)
    if type(model) is not CacheModel:
        raise InvalidIR("expected an analytic cache model")
    warps = ceil_div(program.items, LANES)
    report = aggregate(_stream(program, groups, bases, local), model, bases, Traversal(), groups, warps)
    first, stop = groups.start*LANES, min(program.items, groups.stop*LANES)
    cost = program.allocation.cost
    if (report.read_bytes != (stop-first)*4*cost.loads or report.write_bytes != (stop-first)*4
            or sum(row.requests for row in report.globals) != len(groups)*(1+cost.loads)):
        raise InvalidIR("scalar global transfer count mismatch")
    count = cost.spills+cost.reloads if local else 0
    if sum(row.active_lanes for row in report.local) != count*(stop-first):
        raise InvalidIR("scalar local transfer count mismatch")
    # Adjacent compact loads can join in a single bank word. Stores
    # cannot, so a compact store with two or more lanes needs two passes.
    replays = 0
    if local and not program.scratch.interleave:
        single = int(stop == program.items and stop % LANES == 1)
        replays = (len(groups)-single)*cost.spills
    if sum(row.passes for row in report.local) != count*len(groups)+replays:
        raise InvalidIR("scalar bank arbitration differs from its spill layout")
    return report
