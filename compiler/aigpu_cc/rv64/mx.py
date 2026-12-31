# SPDX-License-Identifier: Apache-2.0
"""Emit Vortex MX tile loops, cooperative scale packs and guarded warp collectives."""

from __future__ import annotations

from contextlib import nullcontext

from ..ir import InvalidIR
from ..lowp.formats import Scale
from ..mx import Action, Operation, Panel, Program
from ..mx.grid import RESULT
from ..mx.instruction import METADATA_WORDS, guards, issue
from ..rv64x.emit import Bank
from ..rv64x.matrix import LANES, WORDS, Role
from ..simt.workers import Group
from .emit import Kernel, scalar_offset
from .tiled import _local, origins


def _guard(k: Kernel, group: Group):
    team = k.stage.mx.storage.workers
    if group == team.participants:
        return nullcontext()
    bounds = []
    if group.first:
        bounds.append(f"warp >= {group.first}u")
    if group.end < team.participants.end:
        bounds.append(f"warp < {group.end}u")
    return k.scope(f"if ({' && '.join(bounds)})")


def _tag(panel: Panel):
    return "a" if panel.role is Role.A else "b"


def _declare(k: Kernel, panel: Panel, batch: tuple[str, ...]):
    operand = panel.source
    data = k.values[operand.port]
    scales = k.values[operand.port + 1]
    data_strides = operand.data_strides
    scale_strides = operand.scale_strides
    first_value = scalar_offset(batch, data_strides.batch)
    first_scale = scalar_offset(batch, scale_strides.batch)
    kind = operand.blocks.format
    element = kind.element.encoding
    tiny = "true" if kind.scale is Scale.E4M3 else "false"
    arguments = (
        element.bits, element.fraction, element.bias, element.largest, tiny,
        operand.blocks.length, operand.lines, data_strides.line, data_strides.contracted,
        scale_strides.line, scale_strides.contracted,
    )
    tag = _tag(panel)
    k.line(f"using Read_{tag} = mx::Reader<{', '.join(map(str, arguments))}>;")
    k.let(f"data_{tag}", f"({data.pointer}) + ({first_value})")
    k.let(f"scales_{tag}", f"({scales.pointer}) + ({first_scale})")


def _base(k: Kernel, panel: Panel, step: str):
    allocation = k.stage.mx.storage
    offset = allocation.base(panel.role, 0) // 4
    pointer = f"local + {offset}u"
    if allocation.slots == 2:
        pointer += f" + (({step}) & 1u) * {allocation.stride//4}u"
    return pointer


def _word(panel: Panel, line: str, group: str, step: str):
    tag = _tag(panel)
    axis = panel.source.axis
    return (f"Read_{tag}::word(data_{tag}, scales_{tag}, origin_{axis} + ({line}), "
            f"{step}, {group}, done, item)")


def _copy(k: Kernel, panel: Panel, writers: Group, step: str):
    tag = _tag(panel)
    first = f"worker - {writers.threads.start}u" if writers.first else "worker"
    header = f"for (uint32_t i = {first}; i < {panel.copies}u; i += {writers.thread_count}u)"
    with k.scope(header):
        k.line(f"auto* destination = {_base(k, panel, step)};")
        with k.scope(f"if (i < {panel.metadata_words}u)"):
            k.let("first_line", f"origin_{panel.source.axis} + (i / {METADATA_WORDS}u) * {LANES}u")
            k.line(f"destination[i] = Read_{tag}::metadata(scales_{tag}, first_line, {step}, "
                   f"i % {METADATA_WORDS}u, done, item);")
        if panel.staged:
            with k.scope("else"):
                k.let("offset", f"i - {panel.metadata_words}u")
                if panel.across:
                    k.let("line", f"offset % {panel.lines}u")
                    k.let("group", f"offset / {panel.lines}u")
                else:
                    k.let("line", f"offset / {WORDS}u")
                    k.let("group", f"offset % {WORDS}u")
                slot = _local(panel.placement.layout, "line", "group")
                k.let("slot", f"{panel.metadata_words}u + {slot}")
                k.line(f"destination[slot] = {_word(panel, 'line', 'group', step)};")


def _fragment(k: Kernel, panel: Panel, bank: Bank):
    tag = _tag(panel)
    axis = panel.source.axis
    k.line(f"const uint32_t* base_{tag} = {_base(k, panel, 'step')};")
    # A register supplied to TCU_LD is uniform across one warp.
    k.let(f"meta_{tag}", f"reinterpret_cast<uintptr_t>(base_{tag} + warp_{axis})")
    for logical in range(WORDS):
        row, index = panel.position(0, logical)
        line = f"warp_{axis} + lane / 2u + {row}u"
        group = f"lane % 2u + {index}u"
        if panel.staged:
            slot = _local(panel.placement.layout, line, group)
            value = f"base_{tag}[{panel.metadata_words}u + {slot}]"
        else:
            value = _word(panel, line, group, "step")
        k.let(bank.name(logical), f"as_float({value})")


def _matrix(k: Kernel):
    program = k.stage.mx
    left = Bank(Role.A, 1)
    right = Bank(Role.B, 2)
    accumulator = Bank(Role.C, 0)
    result = Bank(Role.C, 3)
    for index in range(WORDS):
        k.line(f"const float {accumulator.name(index)} = acc_{index};")
    _fragment(k, program.storage.left, left)
    _fragment(k, program.storage.right, right)
    for line in issue(program.instruction, left, right, accumulator, result):
        k.line(line)
    for index in range(WORDS):
        k.line(f"acc_{index} = {result.name(index)};")


def _collectives(k: Kernel, operations: tuple[Operation, ...], step: str):
    program = k.stage.mx
    for operation in operations:
        with _guard(k, operation.group):
            if operation.action is Action.FENCE:
                k.line("__syncthreads();")
            elif operation.action is Action.ISSUE:
                _matrix(k)
            else:
                panel = program.storage.panel(operation.action.role)
                if operation.ahead:
                    with k.scope(f"if ({step} + 1u < {program.grid.depth.count}u)"):
                        _copy(k, panel, operation.group, f"{step} + 1u")
                else:
                    _copy(k, panel, operation.group, step)


def _finish(k: Kernel, batch: tuple[str, ...]):
    grid = k.stage.mx.grid
    for index in range(WORDS):
        cell = RESULT.piece(0, index)
        with k.scope(""):
            k.let("m", f"origin_m + warp_m + lane / 2u + {cell.row}u")
            k.let("n", f"origin_n + warp_n + lane % 2u + {cell.column}u")
            with k.scope(f"if (m < {grid.product.m}u && n < {grid.product.n}u)"):
                with k.scope(f"if (!finite32(acc_{index}))"):
                    k.line("fail(done, item, Fault::nonfinite_cast);")
                k.store(f"acc_{index}", (*batch, "m", "n"))


def emit(k: Kernel):
    stage = k.stage
    program = stage.mx
    if type(program) is not Program:
        raise InvalidIR("expected a checked MX program")
    grid = program.grid
    rectangle = grid.rectangle
    for line in guards(program.instruction):
        k.line(line)
    with k.scope(f"__kernel void {stage.symbol}(Arguments* __UNIFORM__ args)"):
        k.line("auto* arena = reinterpret_cast<uint8_t*>(args->arena);")
        k.line("auto* local = reinterpret_cast<uint32_t*>(__local_mem());")
        k.line("const uint32_t worker = threadIdx.x;")
        k.let("lane", f"worker % {LANES}u")
        k.let("warp", f"worker / {LANES}u")
        k.let("warp_m", f"(warp / {rectangle.columns}u) * 8u")
        k.let("warp_n", f"(warp % {rectangle.columns}u) * 8u")
        k.line(f"Completion done{{{stage.ordinal}u, Fault::none, 0, 0}};")
        with k.scope(f"for (uint32_t tile = blockIdx.x; tile < {grid.tiles}u; tile += {stage.grid}u)"):
            k.let("item", f"tile * {stage.block}u + worker")
            k.line("++done.work;")
            batch = tuple(origins(k, grid, rectangle.height, rectangle.width).values())
            for panel in program.storage.panels:
                _declare(k, panel, batch)
            for word in range(WORDS):
                k.line(f"float acc_{word} = 0.0f;")
            _collectives(k, program.pipeline.begin, "0u")
            k.line("#pragma clang loop unroll(disable)")
            with k.loop("step", grid.depth.count):
                _collectives(k, program.pipeline.loop, "step")
            with _guard(k, program.storage.workers.consumers):
                _finish(k, batch)
        k.line("record(args, thread(), done);")
