# SPDX-License-Identifier: Apache-2.0
"""Check sparse outputs and instruction snapshots against an independent TFR replay."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass

import numpy as np

from ..ir import InvalidIR, Tensor
from ..ir.types import integer
from ..mx.problem import expand_batch
from ..rv64x.matrix import Role
from ..simt.replay import ReplayLimits
from .fragments import Fragment, Issue, prepare
from .instruction import physical
from .reference import Sources, epilogue
from .schedule import Program


@dataclass(frozen=True, slots=True)
class Receipt:
    matrices: int
    metadata_loads: int
    micro_ops: int
    lane_reductions: int
    products: int
    stored: int

    def check(self, program):
        g = program.grid
        if (self.matrices != g.matrix_ops or self.metadata_loads != self.matrices
                or self.micro_ops != self.matrices*16 or self.lane_reductions != program.cost.reductions
                or self.products != g.issued_macs or self.stored != g.product.operation.type.numel):
            raise InvalidIR("sparse replay traffic differs from launch geometry")

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Replay:
    output: Tensor
    receipt: Receipt


def _operands(program, inputs):
    if type(program) is not Program or not isinstance(inputs, Mapping):
        raise InvalidIR("expected a compiled sparse program and named operands")
    p = program.problem
    if set(inputs) != set(p.operation.inputs):
        raise InvalidIR("sparse replay expects exactly the program operands")
    return Sources(p, tuple(inputs[n] for n in p.operation.inputs))


def _store(area, batch, registers, result):
    stores = 0
    for row in range(area.height):
        for column in range(area.width):
            lane = 2*(row%4)+column%2
            logical = (row//4)*4+column//2
            fpr = physical(Role.C, logical)
            result[(*batch, area.row+row, area.column+column)] = registers.word(fpr, lane)
            stores += 1
    return stores


def replay(program: Program, inputs: Mapping[str, Tensor], *, limits: ReplayLimits = ReplayLimits()):
    if type(program) is not Program or type(limits) is not ReplayLimits:
        raise InvalidIR("expected a sparse program and replay limits")
    grid = program.grid
    p = grid.product
    limits.check(grid.matrix_ops, p.operation.type.numel)
    data = _operands(program, inputs)
    result = np.empty((*p.batch, p.m, p.n), dtype="<u4")
    instructions = visits = stored = 0
    for block in range(grid.blocks):
        for tile in grid.persistent(block):
            batch = expand_batch(tile.batch, p.batch)
            for warp in grid.consumers.warps:
                area = grid.warp(tile.ordinal, warp)
                state = Fragment.zeros()
                for step in range(grid.depth.count):
                    issue = prepare(data, program, tile.ordinal, warp, step, state)
                    state = issue.run()
                    instructions += 1
                    visits += 16
                stored += _store(area, batch, state, result)
    receipt = Receipt(instructions, instructions, visits, visits*8, visits*16*p.kind.packing, stored)
    receipt.check(program)
    array = result.view("<i4" if p.kind.input.integral else "<f4")
    output = epilogue(p, data.args, array)
    return Replay(output, receipt)


def capture(program: Program, inputs, tile: int, warp: int, step: int, *,
            limits: ReplayLimits = ReplayLimits()):
    """A logical instruction snapshot including the carry from earlier depth steps."""
    if type(program) is not Program or type(limits) is not ReplayLimits:
        raise InvalidIR("expected a sparse program and replay limits")
    g = program.grid
    g.warp(tile, warp)
    integer(step, "sparse depth step", 0, g.depth.count-1)
    limits.check(step+1, 64)
    data = _operands(program, inputs)
    state = Fragment.zeros()
    for previous in range(step):
        state = prepare(data, program, tile, warp, previous, state).run()
    return prepare(data, program, tile, warp, step, state)


def compare(issue: Issue, observed: Fragment, *, max_errors=8):
    """Find exact register disagreements and recover their producer lanes."""
    if type(issue) is not Issue or type(observed) is not Fragment or observed.role is not Role.C:
        raise InvalidIR("expected sparse source and destination register files")
    integer(max_errors, "sparse mismatch detail limit", 0, 64)
    expected = issue.run()
    details = []
    count = 0
    for r in range(8):
        for c in range(8):
            lane = 2*(r%4)+c%2
            fpr = physical(Role.C, (r//4)*4+c//2)
            first = expected.word(fpr, lane)
            second = observed.word(fpr, lane)
            if first != second:
                count += 1
                if len(details) < max_errors:
                    details.append({
                        "row": r, "column": c, "fpr": fpr, "lane": lane,
                        "expected": first, "observed": second,
                        "steps": [step.describe() for step in issue.explain(r, c)],
                    })
    return {"equal": count == 0, "mismatches": count, "details": details}
