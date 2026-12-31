# SPDX-License-Identifier: Apache-2.0
"""Textual collective schedules and machine-word inspection for dense WGMMA."""

from __future__ import annotations

from ..ir import InvalidIR
from ..rv64x.matrix import LANES, Role
from .instruction import Instruction, MicroOp
from .pipeline import Action
from .planner import Program


def _lanes(op: MicroOp):
    insn = op.instruction
    for lane in range(LANES):
        row, column = insn.result_position(lane, op.accumulator)
        fields = {"lane": lane, "row": row, "column": column}
        if insn.register_left:
            fields["a_lanes"] = [insn.input_register(row, op.group+i)[0] for i in range(2)]
        yield fields


def disassemble(word: int, *, expansion: bool = False):
    instruction = Instruction.decode(word)
    result = {**instruction.describe(), "assembly": instruction.asm}
    if expansion:
        result["micro_ops"] = [
            {**op.describe(), "destinations": list(_lanes(op))} for op in instruction.micro_ops()
        ]
    return result


def _panel(program, binding):
    role = "a" if binding.role is Role.A else "b"
    lines = [f"  %{role} = {binding.layout.value} "
             f"lines={binding.lines} stride=[{binding.line_stride},{binding.k_stride}] "
             f"fetch={binding.fetch.value}"]
    if binding.staged:
        base = program.storage.base(binding.role, 0)
        lines.append(f"  %desc_{role} = lmem.view %{role} "
                     f"base={base} pitch={binding.pitch} stripe={binding.stripe} "
                     f"run={binding.order.run}")
    return lines


def _commands(program, commands, *, initial: bool):
    for command in commands:
        team = command.team
        label = f"    warp[{team.first}:{team.end}]"
        if command.action is Action.FENCE:
            yield f"{label} cta_fence"
        elif command.action is Action.ISSUE:
            if program.instruction.register_left:
                yield f"{label} f24:f27 = pack %a step=%k"
                arguments = "f24:f27, x11=%desc_b"
            else:
                arguments = "x10=%desc_a, x11=%desc_b"
            last = program.grid.width-1
            yield (f"{label} f0:f{last} = wgmma_sync {arguments}, f0:f{last} "
                   f"step=%k word=0x{program.instruction.word:08x}")
        else:
            operand = "a" if command.action is Action.LEFT else "b"
            step = str(command.ahead) if initial else "%k"
            guard = ""
            if not initial and command.ahead:
                step += f"+{command.ahead}"
                guard = f" if {step}<{program.grid.depth.count}"
            yield f"{label} pack %{operand} -> %desc_{operand} step={step}{guard}"


def listing(program: Program):
    if type(program) is not Program:
        raise InvalidIR("expected a WGMMA program")
    grid = program.grid
    storage = program.storage
    product = program.product
    operation = product.operation
    expression = " ".join(f"%{name}" for name in operation.inputs)
    lines = [
        f"wgmma @{operation.name}({expression}) {grid.kind.input.value} -> {grid.kind.accumulator.value}",
        f"  grid blocks={grid.blocks} tiles={grid.tiles} traversal={grid.traversal.order.value}",
        f"  cta warps={grid.warps} consumers={grid.consumers} producers={grid.producers} "
        f"shape=[{grid.height},{grid.width},{grid.depth.tile}]",
        f"  lmem bytes={storage.local_bytes} slots={storage.slots} stride={storage.stride}",
        *_panel(program, storage.left),
        *_panel(program, storage.right),
        f"  clear f0:f{grid.width-1}",
    ]
    if program.pipeline.initial:
        lines.append("  prologue")
        lines.extend(_commands(program, program.pipeline.initial, initial=True))
    lines.append(f"  loop %k in [0,{grid.depth.count})")
    lines.extend(_commands(program, program.pipeline.loop, initial=False))
    bias = f" + %{operation.inputs[2]}" if product.bias else ""
    lines.append(f"  warp[0:{grid.consumers}] store f0:f{grid.width-1}{bias} "
                 f"activation={operation.options['activation']} bounds=[{product.m},{product.n}]")
    return "\n".join(lines)
