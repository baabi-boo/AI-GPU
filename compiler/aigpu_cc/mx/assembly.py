# SPDX-License-Identifier: Apache-2.0
"""Human-readable scaled matrix regions, physical FPR constraints and scale selectors."""

from __future__ import annotations

from typing import Iterator

from ..ir import InvalidIR
from ..rv64x.matrix import Role, micro_operations
from .instruction import Instruction, Load, Sequence
from .pipeline import Action, Operation
from .planner import Program
from .storage import Panel


def _tag(role: Role):
    return "a" if role is Role.A else "b"


def _layout(program: Program, panel: Panel):
    stride = program.storage.stride
    offset = program.storage.base(panel.role, 0)
    tag = _tag(panel.role)
    metadata = panel.metadata_words * 4
    yield f"  %scale_{tag} = lmem.alloc {metadata} bytes @{offset} stride {stride}"
    if panel.staged:
        layout = panel.placement.layout
        shift = "none" if layout.xor_shift is None else str(layout.xor_shift)
        yield (f"  %panel_{tag} = lmem.alloc {layout.bytes} bytes @{offset+metadata} stride {stride} "
               f"transpose={int(layout.transpose)} interleave={int(layout.interleave)} xor={shift}")


def _collective(program: Program, op: Operation) -> Iterator[str]:
    group = op.group
    prefix = f"    warps[{group.first}:{group.end}]"
    slots = program.storage.slots
    if op.action is Action.FENCE:
        yield f"{prefix} cta.barrier"
        return
    if op.action is Action.ISSUE:
        for panel in program.storage.panels:
            tag = _tag(panel.role)
            source = program.product.operation.inputs[panel.source.port]
            location = f"%panel_{tag}[%step % {slots}]" if panel.staged else f"@{source}"
            fetch = "lmem" if panel.staged else "guarded_global"
            yield f"{prefix} %{tag} = {fetch}.fragment {location}"
        for role in (Role.A, Role.B):
            tag = _tag(role)
            selector = 16 if role is Role.A else 17
            yield f"{prefix} tcu_ld.mx x{selector}, %scale_{tag}[%step % {slots}]"
        yield (f"{prefix} %acc = wmma_sync.{program.instruction.format.value} %a, %b, %acc "
               f"word=0x{program.instruction.word:08x}")
        return
    panel = program.storage.panel(op.action.role)
    tag = _tag(panel.role)
    source, scale = program.product.operation.inputs[panel.source.port:panel.source.port+2]
    step = "(%step + 1)" if op.ahead else "%step"
    slot = f"[{step} % {slots}]"
    if op.ahead:
        prefix += f" if {step} < {program.grid.depth.count}"
    yield f"{prefix} pack.scale @{scale} -> %scale_{tag}{slot} words={panel.metadata_words}"
    if panel.staged:
        order = "line_first" if panel.across else "k_first"
        yield f"{prefix} pack.{order} @{source}, @{scale} -> %panel_{tag}{slot} words={panel.data_words}"


def listing(program: Program):
    if type(program) is not Program:
        raise InvalidIR("expected a checked MX matrix program")
    grid = program.grid
    product = program.product
    matrix = program.instruction
    storage = program.storage
    lines = [
        f"simt.dot_scaled @{product.operation.name} [{product.m}, {product.n}, {product.k}] {{",
        f"  format {matrix.format.value}, scale {matrix.format.scale.value}, group {matrix.format.group}",
        f"  grid {grid.blocks} blocks, {grid.tiles} tiles, order {grid.traversal.order.value}",
        f"  cta {grid.rectangle.rows}x{grid.rectangle.columns} consumers, {grid.producers} producers",
        f"  staging {storage.staging.value}, {storage.local_bytes} bytes, {storage.slots} slots",
    ]
    for panel in storage.panels:
        lines.extend(_layout(program, panel))
    lines.append("  ^init(%step = 0, %acc = fp32.zero)")
    for op in program.pipeline.begin:
        lines.extend(_collective(program, op))
    lines.append(f"  ^loop(%step in 0..{grid.depth.count}, depth {matrix.depth}, carry %acc)")
    for op in program.pipeline.loop:
        lines.extend(_collective(program, op))
    lines.extend((
        f"  ^finish(warps[0:{grid.rectangle.warps}])",
        f"    masked_store.finite %acc -> @{product.operation.name}",
        "}",
    ))
    return "\n".join(lines)


def decode(words: tuple[int, ...], *, expansion: bool = False):
    """Disassemble either one instruction or both metadata loads plus a WMMA."""
    if type(words) is not tuple or type(expansion) is not bool:
        raise InvalidIR("expected an immutable MX instruction stream and expansion flag")
    if len(words) == 3:
        sequence = Sequence.decode(*words)
        matrix = sequence.matrix
        result = sequence.describe()
    elif len(words) == 1:
        if Load.matches(words[0]):
            load = Load.decode(words[0])
            if expansion:
                raise InvalidIR("a scale load has no matrix micro-ops to expand")
            return load.describe()
        matrix = Instruction.decode(words[0])
        result = matrix.describe()
    else:
        raise InvalidIR("provide one MX instruction or an ordered bundle of three words")
    result["assembly"] = matrix.asm
    result["registers"] = [role.describe() for role in Role]
    if expansion:
        operations = []
        for op in micro_operations():
            first = op.k * matrix.scalar_slots * 2
            end = first + matrix.scalar_slots * 2
            cells = []
            for lane in range(8):
                row, column = op.destination(lane)
                group = first // matrix.format.group
                cells.append({
                    "lane": lane,
                    "a_scale_byte": row * matrix.factors + group,
                    "b_scale_byte": column * matrix.factors + group,
                    "a_from": [op.source_a(lane, word) for word in range(2)],
                    "b_from": [op.source_b(lane, word) for word in range(2)],
                })
            operations.append({**op.describe(), "first_k": first, "stop_k": end, "sources": cells})
        result["micro_ops"] = operations
    return result
