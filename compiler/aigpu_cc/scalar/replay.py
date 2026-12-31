# SPDX-License-Identifier: Apache-2.0
"""Replay encoded physical register transfers in bounded data-parallel host packets."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import prod

import numpy as np

from ..ir import InvalidIR, Tensor
from ..ir.types import integer
from ..reference import Limits
from ..reference.maps import check_bindings, packets
from .program import Program


@dataclass(frozen=True, slots=True)
class Sample:
    """A single instruction's physical inputs and result, observed at one logical item."""

    instruction: int
    asm: str
    inputs: tuple[int, ...]
    bits: int
    operand: str | None
    offset: int | None

    def describe(self):
        result = {
            "instruction": self.instruction,
            "asm": self.asm,
            "inputs": [f"{x:08x}" for x in self.inputs],
            "bits": f"{self.bits:08x}",
        }
        if self.operand is not None:
            result.update({"base": self.operand, "offset_bytes": self.offset})
        return result


@dataclass(frozen=True, slots=True)
class Trace:
    item: int
    thread: int
    coordinate: tuple[int, ...]
    samples: tuple[Sample, ...]

    def describe(self):
        return {
            "item": self.item, "thread": self.thread, "coordinate": self.coordinate,
            "samples": [sample.describe() for sample in self.samples],
        }


@dataclass(frozen=True, slots=True)
class Receipt:
    """Per-lane instruction counts summed over all active output positions."""

    elements: int
    operations: int
    loads: int
    spills: int
    reloads: int
    stores: int

    @property
    def work(self):
        return self.operations+self.loads+self.spills+self.reloads+self.stores

    @classmethod
    def of(cls, program):
        cost = program.allocation.cost
        n = program.items
        return cls(n, cost.operations*n, cost.loads*n, cost.spills*n, cost.reloads*n, n)

    def describe(self):
        return {**asdict(self), "work": self.work}


@dataclass(frozen=True, slots=True)
class Replay:
    output: Tensor
    receipt: Receipt
    trace: Trace | None


def _arithmetic(bits, bank):
    """Decode the register and rounding fields independently of SSA and allocator actions."""
    x = bank[(bits >> 15) & 31]
    y = bank[(bits >> 20) & 31]
    func = bits >> 25
    mode = (bits >> 12) & 7
    if func == 0x10:
        sources = (x, y)
        sign = np.uint32(1 << 31)
        if mode == 1:
            return sources, (x & ~sign) | (~y & sign)
        if mode == 2:
            return sources, x ^ (y & sign)
        raise InvalidIR("unexpected sign injection")
    if mode:
        raise InvalidIR("scalar arithmetic must use RNE")
    a = x.view("<f4")
    if func == 44 and not (bits >> 20) & 31:
        sources = (x,)
        result = np.sqrt(a)
    else:
        sources = (x, y)
        b = y.view("<f4")
        if func == 0:
            result = np.add(a, b)
        elif func == 4:
            result = np.subtract(a, b)
        elif func == 8:
            result = np.multiply(a, b)
        elif func == 12:
            result = np.divide(a, b)
        else:
            raise InvalidIR("unknown scalar arithmetic opcode")
    raw = result.view("<u4")
    # RISC-V arithmetic produces the canonical quiet NaN. Sign
    # injection and memory transfers instead preserve payload bits.
    raw[np.isnan(result)] = 0x7fc00000
    return sources, raw


def _coordinates(shape, item):
    return tuple((item//prod(shape[i+1:])) % dim for i, dim in enumerate(shape))


def _offset(program, key, coord, immediate, tid):
    if key == "scratch":
        return program.scratch.offset(tid, program.scratch.slot(immediate))
    if key == "out":
        strides = program.operation.type.strides
    else:
        shape = program.operation.type.shape
        strides = program.operands[int(key[3:])].broadcast_strides(shape)
    return 4 * sum(i*s for i, s in zip(coord, strides, strict=True))


def _packet(program, pieces, begin, watch):
    bank = [None]*32
    local = [None]*program.scratch.slots
    inputs = {f"src{i}": packet.view("<u4") for i, packet in enumerate(pieces)}
    result = None
    trace = []
    if watch is not None:
        coord = _coordinates(program.operation.type.shape, watch)
        tid = watch % program.block
        point = watch-begin
    for index, word in enumerate(program.words):
        bits = word.bits
        opcode = bits & 127
        dest = (bits >> 7) & 31
        base = word.address
        displacement = 0
        sources = ()
        if opcode == 0x07:
            displacement = bits >> 20
            if base == "scratch":
                value = local[program.scratch.slot(displacement)]
            else:
                value = inputs[base]
            bank[dest] = value
        elif opcode == 0x27:
            displacement = (bits >> 25) << 5 | dest
            value = bank[(bits >> 20) & 31]
            sources = (value,)
            if base == "scratch":
                local[program.scratch.slot(displacement)] = value
            else:
                result = value
        elif opcode == 0x53:
            sources, value = _arithmetic(bits, bank)
            bank[dest] = value
        else:
            raise InvalidIR("unexpected instruction in scalar replay")
        if value is None:
            raise InvalidIR("physical operand used before initialization")
        if watch is not None:
            offset = _offset(program, base, coord, displacement, tid) if base is not None else None
            operands = tuple(int(x[point]) for x in sources)
            trace.append(Sample(index, word.text, operands, int(value[point]), base, offset))
    if result is None:
        raise InvalidIR("map did not store its result")
    return result, Trace(watch, tid, coord, tuple(trace)) if watch is not None else None


def replay(program, args, *, limits=Limits(), packet=8192, watch=None):
    """Replay a complete program, optionally recording each physical action for one position."""
    if type(program) is not Program or type(limits) is not Limits:
        raise InvalidIR("expected a scalar register program and host limits")
    if (type(args) not in (tuple, list) or len(args) != len(program.operands)
            or not all(type(v) is Tensor and v.type == t for v, t in zip(args, program.operands))):
        raise InvalidIR("map replay requires the exact operand types")
    limits.check_node(program.operation, program.operands)
    if program.work > limits.max_work:
        raise InvalidIR("scalar machine work exceeds reference limit")
    check_bindings(program.operation, args)
    integer(packet, "machine replay width", 1, 65536)
    if watch is not None:
        integer(watch, "map item", 0, program.items-1)
    t = program.operation.type
    out = np.empty(t.numel, dtype="<u4")
    trace = None
    with np.errstate(invalid="ignore", over="ignore", divide="ignore", under="ignore"):
        for begin, end, pieces in packets(args, t.shape, t.numel, packet):
            here = watch if watch is not None and begin <= watch < end else None
            words, found = _packet(program, pieces, begin, here)
            out[begin:end] = words
            if found:
                trace = found
    output = Tensor.from_array(out.view("<f4").reshape(t.shape), t)
    return Replay(output, Receipt.of(program), trace)
