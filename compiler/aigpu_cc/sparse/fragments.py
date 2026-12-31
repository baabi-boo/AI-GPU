# SPDX-License-Identifier: Apache-2.0
"""Reconstruct physical registers and replay the sparse selector and FEDP data path."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from ..ir import InvalidIR
from ..ir.types import integer
from ..mx.problem import expand_batch
from ..rv64x.dense import Dot, dot
from ..rv64x.matrix import MatrixType, Role
from .instruction import MicroOp, logical, micro_ops, physical, words
from .metadata import Packet
from .reference import Sources
from .schedule import Program


@dataclass(frozen=True, slots=True)
class Fragment:
    """Vectors are indexed by physical FPR offset, then source lane."""

    role: Role
    vectors: tuple[tuple[int, ...], ...]

    def __post_init__(self):
        if type(self.vectors) is not tuple or len(self.vectors) != len(words(self.role)):
            raise InvalidIR("wrong sparse register count")
        for vector in self.vectors:
            if type(vector) is not tuple or len(vector) != 8:
                raise InvalidIR("a sparse register requires eight lanes")
            for value in vector:
                integer(value, "fragment word", 0, 0xffffffff)

    @classmethod
    def load(cls, role, read):
        data = []
        for offset in words(role):
            index = logical(role, role.first_register+offset)
            data.append(tuple(read(lane, index) for lane in range(8)))
        return cls(role, tuple(data))

    @classmethod
    def zeros(cls):
        return cls(Role.C, ((0,)*8,)*8)

    @classmethod
    def parse(cls, role, record):
        if not isinstance(record, Mapping):
            raise InvalidIR("expected a mapping from FPR names to ordered lane words")
        names = tuple(f"f{role.first_register+i}" for i in words(role))
        if set(record) != set(names):
            raise InvalidIR(f"wrong physical FPRs for {role.value}")
        values = []
        for name in names:
            row = record[name]
            if type(row) not in (list, tuple) or len(row) != 8:
                raise InvalidIR("a sparse register requires eight lanes")
            values.append(tuple(row))
        return cls(role, tuple(values))

    def word(self, register, lane):
        first = self.role.first_register
        integer(register, "sparse register", first, first+len(self.vectors)-1)
        offset = register-first
        return self.vectors[offset][integer(lane, "sparse register lane", 0, 7)]

    def describe(self):
        return {f"f{i+self.role.first_register}": list(v) for i, v in enumerate(self.vectors)}


@dataclass(frozen=True, slots=True)
class Step:
    op: MicroOp
    lane: int
    source_lanes: tuple[tuple[int, int, int], tuple[int, int, int]]
    candidates: tuple[int, ...]
    pair_masks: tuple[int, int]
    reduction: Dot

    def describe(self):
        return {
            "micro_op": self.op.describe(), "lane": self.lane,
            "sources_a_lo_hi": self.source_lanes, "dense_b": self.candidates,
            "pair_masks": self.pair_masks, "reduction": self.reduction.describe(),
        }


@dataclass(frozen=True, slots=True)
class Issue:
    load: Packet
    a: Fragment
    b: Fragment
    c: Fragment

    def __post_init__(self):
        if type(self.load) is not Packet:
            raise InvalidIR("expected a sparse metadata packet")
        for source, role in zip((self.a, self.b, self.c), Role, strict=True):
            if type(source) is not Fragment or source.role is not role:
                raise InvalidIR("incorrect sparse register class")

    @property
    def kind(self):
        return self.load.kind

    @classmethod
    def parse(cls, data):
        if type(data) is not dict or set(data) != {"kind", "a", "b", "c", "selectors"}:
            raise InvalidIR("sparse capture requires format, selectors and A, B, C register files")
        selectors = data["selectors"]
        if type(selectors) not in (tuple, list):
            raise InvalidIR("expected sparse selector words in lane order")
        try:
            kind = MatrixType(data["kind"])
        except (ValueError, TypeError) as exc:
            raise InvalidIR("unknown sparse capture element type") from exc
        return cls(Packet(kind, tuple(selectors)), Fragment.parse(Role.A, data["a"]),
                   Fragment.parse(Role.B, data["b"]), Fragment.parse(Role.C, data["c"]))

    def describe(self):
        return {
            "kind": self.kind.value, "selectors": self.load.words,
            "a": self.a.describe(), "b": self.b.describe(), "c": self.c.describe(),
        }

    def reduce(self, op: MicroOp, lane: int, accumulator: int):
        """Resolve producer and candidate lanes before evaluating the two-word dot."""
        fpr_a, fpr_b, _ = op.registers
        row, _ = op.destination(lane)
        sources = tuple(op.sources(lane, word) for word in range(2))
        left = tuple(self.a.word(fpr_a, source[0]) for source in sources)
        choices = tuple(self.b.word(fpr_b, index) for source in sources for index in source[1:])
        masks = tuple(self.load.pair_mask(row, op.k*2+i) for i in range(2))
        right = tuple(self.load.gather(row, op.k*2+i, choices[2*i], choices[2*i+1]) for i in range(2))
        result = dot(self.kind, left, right, accumulator)
        return Step(op, lane, sources, choices, masks, result)

    def explain(self, row: int, column: int):
        m, r = divmod(integer(row, "warp row", 0, 7), 4)
        n, c = divmod(integer(column, "warp column", 0, 7), 2)
        lane = r*2+c
        register = physical(Role.C, m*4+n)
        accumulator = self.c.word(register, lane)
        steps = []
        for k in range(2):
            step = self.reduce(MicroOp(m, n, k), lane, accumulator)
            steps.append(step)
            accumulator = step.reduction.word
        return tuple(steps)

    def run(self):
        registers = [list(v) for v in self.c.vectors]
        for op in micro_ops():
            vector = registers[op.registers[2]]
            for lane in range(8):
                step = self.reduce(op, lane, vector[lane])
                vector[lane] = step.reduction.word
        return Fragment(Role.C, tuple(tuple(v) for v in registers))


def prepare(data: Sources, program: Program, tile: int, warp: int, step: int, c: Fragment):
    """Feed the selected register tile, zeroing ragged rows, columns and K coordinates."""
    g = program.grid
    p = data.problem
    if g.product != p:
        raise InvalidIR("sparse fragment source and schedule differ")
    area = g.warp(tile, warp)
    first = g.depth.start(step)
    batch = expand_batch(area.batch, p.batch)
    metadata = data.masks[batch]
    values = data.values[batch]
    right = data.right[batch]
    size = p.kind.packing
    bits = p.kind.input.bits

    def mask(row, group):
        line = area.row+row
        index = first//4+group
        if line >= p.m or index >= p.geometry.groups:
            return 3
        return int(metadata[line, index])

    def read_a(lane, word):
        row, group = program.storage.left.location(lane, word)
        line = area.row+row
        start = first//2 + group*size
        result = 0
        if line < p.m:
            for i in range(min(size, p.geometry.width-start)):
                result |= int(values[line, start+i]) << (i*bits)
        return result

    def read_b(lane, word):
        col, group = program.storage.right.location(lane, word)
        line = area.column+col
        start = first+group*size
        result = 0
        if line < p.n:
            for i in range(min(size, p.k-start)):
                result |= int(right[start+i, line]) << (i*bits)
        return result

    return Issue(Packet.pack(p.kind, mask), Fragment.load(Role.A, read_a),
                 Fragment.load(Role.B, read_b), c)
