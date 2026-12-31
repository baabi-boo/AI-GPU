# SPDX-License-Identifier: Apache-2.0
"""Readable listings of scheduled SIMT regions and their physical RV64X constraints."""

from __future__ import annotations

from typing import Iterator

from ..ir import InvalidIR
from ..rv64x import MatrixInstruction, Role, micro_operations
from .ir import Block, Opcode, Program, Value


def _value(value: Value) -> str:
    fragment = value.fragment
    role = fragment.role
    return f"%{value.id}: !{role.value}<{fragment.dtype.value}>"


def _block(program: Program, block: Block) -> Iterator[str]:
    argument = "" if block.argument is None else _value(block.argument)
    yield f"  ^{block.region.value}({argument}):"
    for op in block.instructions:
        result = _value(op.result) + " = " if op.result else ""
        operands = [f"%{ident}" for ident in op.operands]
        flags = []
        if op.panel is not None:
            binding = program.allocation.operand(op.panel).binding
            operands.append(f"@{program.product.operation.inputs[binding.source]}")
            flags.append(f"ahead={op.ahead}")
            flags.append(f"fetch={binding.fetch.value}")
        if op.code in (Opcode.GLOBAL, Opcode.LOCAL):
            operand = program.allocation.operand(op.result.role)
            if operand.staged:
                operands.append(f"%panel_{operand.role.value}")
            else:
                operands.append(f"@{program.product.operation.inputs[operand.binding.source]}")
                flags.append(f"fetch={operand.binding.fetch.value}")
        if op.code is Opcode.MMA:
            flags.append(f"word=0x{program.instruction.word:08x}")
        if op.code is Opcode.BIAS:
            operands.append(f"@{program.product.operation.inputs[2]}")
            if program.product.accumulator.integral:
                flags.append("checked")
        if op.code is Opcode.STORE:
            operands.append(f"@{program.product.operation.name}")
        suffix = f" [{', '.join(flags)}]" if flags else ""
        params = ", ".join(operands)
        yield f"    {result}{op.scope.value}.{op.code.value}({params}){suffix}"
    if block.output is not None:
        yield f"    yield %{block.output}"


def listing(program: Program) -> str:
    if type(program) is not Program:
        raise InvalidIR("expected a SIMT matrix program")
    grid = program.grid
    rect = grid.rectangle
    allocation = program.allocation
    product = program.product
    lines = [
        f"simt.matmul @{product.operation.name} [{product.m}, {product.n}, {product.k}] {{",
        f"  grid {grid.blocks} blocks, {grid.tiles} tiles, order {grid.traversal.order.value}",
        f"  cta {rect.rows}x{rect.columns} consumers, {grid.producers} producers, "
        f"{rect.height}x{rect.width} destinations",
        f"  staging {allocation.mode.value}, {allocation.local_bytes} bytes, {allocation.slots} slots",
    ]
    for operand in allocation.staged:
        name = operand.role.value
        layout = operand.placement.layout
        workers = allocation.writers(operand.role)
        lines.append(f"  %panel_{name} = lmem.alloc [{layout.rows}, {layout.columns}] "
                     f"@{allocation.base(operand.role, 0)} stride {allocation.stride} "
                     f"writers [{workers.first},{workers.end})")
    lines.extend(_block(program, program.begin))
    lines.append(f"  for %step in 0..{grid.depth.count} depth {grid.kind.depth}")
    lines.extend(_block(program, program.loop))
    lines.append("  masked outputs")
    lines.extend(_block(program, program.end))
    lines.append("}")
    return "\n".join(lines)


def disassemble(word: int, *, expansion: bool = False) -> dict:
    instruction = MatrixInstruction.decode(word)
    record = {
        **instruction.describe(),
        "assembly": instruction.asm,
        "registers": [role.describe() for role in Role],
    }
    if expansion:
        record["microtiles"] = [op.describe() for op in micro_operations()]
    return record
