# SPDX-License-Identifier: Apache-2.0
"""Emit dense WGMMA bundles and CTA-local descriptor rings for RV64."""

from __future__ import annotations

from contextlib import nullcontext

from ..ir import InvalidIR
from ..rv64x.matrix import LANES, Role
from ..simt.workers import Group
from ..wgmma import Action, Binding, Operation, Program, Source
from ..wgmma.instruction import BYTES_PER_LINE, K_WORDS, ROWS
from .elementwise import activation
from .emit import Kernel, constrain
from .tiled import _index, origins
from .wmma import packed_word


def _team(k: Kernel, team: Group):
    """All masks are warp-uniform. A CTA fence has no predicate."""
    full = k.stage.wgmma.storage.workers.participants
    tests = []
    if team.first:
        tests.append(f"warp >= {team.first}u")
    if team.end != full.end:
        tests.append(f"warp < {team.end}u")
    if not tests:
        return nullcontext()
    return k.scope(f"if ({' && '.join(tests)})")


def _base(k: Kernel, binding: Binding, step: str, *, issue: bool):
    """CTA-relative byte address of one copy buffer or one descriptor."""
    storage = k.stage.wgmma.storage
    terms = [f"{storage.base(binding.role, 0)}u"]
    if storage.slots > 1:
        terms.append(f"(({step}) % {storage.slots}u) * {storage.stride}u")
    if issue and binding.role is Role.A:
        terms.append(f"warp * {ROWS*BYTES_PER_LINE}u")
    return " + ".join(terms)


def _copy(k: Kernel, op: Operation, batch: dict[str, str], step: str):
    binding = k.stage.wgmma.storage.binding(op.action.role)
    lines = binding.lines
    run = binding.order.run
    stripe = binding.stripe
    start = f"worker - {op.team.threads.start}u"
    bound = f"load < {binding.words}u"
    next_load = f"load += {op.team.thread_count}u"
    with k.scope(f"for (uint32_t load = {start}; {bound}; {next_load})"):
        k.let("line", f"(load / {run}u) % {lines}u")
        k.let("group", f"(load / {run*lines}u) * {run}u + load % {run}u")
        if binding.layout is Source.LINEAR:
            k.let("word", f"line * {K_WORDS}u + group")
        elif binding.layout is Source.BLOCK:
            k.let("stripe", f"(line / {stripe}u) * {stripe*K_WORDS}u")
            k.let("word", f"stripe + ((group / 2u) * {stripe}u + line % {stripe}u) * 2u + group % 2u")
        else:
            raise InvalidIR("cannot stage a WGMMA register layout")
        value = packed_word(k, binding, batch, "line", "group", step)
        base = _base(k, binding, step, issue=False)
        k.line(f"local[({base}) / 4u + word] = {value};")


def _descriptor(k: Kernel, binding: Binding, number: int):
    offset = _base(k, binding, "step", issue=True)
    pitch = binding.pitch // 4
    bits = f"(lmem_offset + {offset}) | ({pitch}u << 18u)"
    name = f"desc_{number}"
    k.line(f'register uint32_t {name} __asm__("x{number}") = {bits};')
    return f'"r"({name})'


def _issue(k: Kernel, batch: dict[str, str]):
    program = k.stage.wgmma
    instruction = program.instruction
    storage = program.storage
    inputs = []
    outputs = []
    # Compute A before reserving physical registers. This avoids clobbers
    # from a scalar instruction or a call used by the address expressions.
    if instruction.register_left:
        for number in range(24, 28):
            row, group = instruction.input_position(0, number)
            m = f"warp * {ROWS}u + lane / 2u + {row}u"
            g = f"lane % 2u + {group}u"
            packed = packed_word(k, storage.left, batch, m, g, "step")
            k.let(f"a_{number}", f"as_float({packed})")
        for number in range(24, 28):
            k.line(f'register float fa_{number} __asm__("f{number}") = a_{number};')
            inputs.append(f'"f"(fa_{number})')
    else:
        inputs.append(_descriptor(k, storage.left, 10))
    inputs.append(_descriptor(k, storage.right, 11))
    for number in range(instruction.accumulators):
        k.line(f'register float d_{number} __asm__("f{number}") = acc_{number};')
        outputs.append(f'"+f"(d_{number})')
    k.line(f'__asm__ volatile ("{instruction.asm}"')
    k.line(f"  : {', '.join(outputs)}")
    k.line(f"  : {', '.join(inputs)}")
    k.line('  : "memory");')
    for number in range(instruction.accumulators):
        k.line(f"acc_{number} = d_{number};")


def _collective(k: Kernel, op: Operation, batch: dict[str, str], *, initial: bool):
    program = k.stage.wgmma
    if op.action is Action.FENCE:
        if op.team != program.storage.workers.participants:
            raise InvalidIR("WGMMA cannot issue a predicated barrier")
        k.line("__syncthreads();")
        return
    with _team(k, op.team):
        if op.action.copy:
            if initial:
                _copy(k, op, batch, f"{op.ahead}u")
            elif op.ahead:
                with k.scope(f"if (step + {op.ahead}u < {program.grid.depth.count}u)"):
                    _copy(k, op, batch, f"step + {op.ahead}u")
            else:
                _copy(k, op, batch, "step")
        elif op.action is Action.ISSUE and not initial:
            _issue(k, batch)
        else:
            raise InvalidIR("unexpected WGMMA pipeline action")


def _write(k: Kernel, batch: dict[str, str]):
    program = k.stage.wgmma
    grid = program.grid
    product = program.product
    variables = {**batch, "m": "m", "n": "n"}
    index = _index(product.result, variables)
    for number in range(grid.width):
        row, column = program.instruction.result_position(0, number)
        with k.scope(""):
            k.let("m", f"origin_m + warp * {ROWS}u + lane / 2u + {row}u")
            k.let("n", f"origin_n + lane % 2u + {column}u")
            test = f"if (m < {product.m}u && n < {product.n}u)"
            with k.scope(test) if grid.rows.waste or grid.columns.waste else nullcontext():
                word = f"acc_{number}"
                value = word if k.dtype.floating else f"int64_t(int32_t(bits({word})))"
                if product.bias:
                    bias = k.values[2].read(_index(product.bias, variables))
                    added = f"{value} + {bias}"
                    k.let("biased", constrain(added, k.dtype) if k.dtype.integral else added)
                    value = "biased"
                k.store(activation(k.opts["activation"], value, k.dtype), index)


def emit(k: Kernel):
    """Emit complete warps even for masked rows, columns and depth."""
    stage = k.stage
    program = stage.wgmma
    if type(program) is not Program:
        raise InvalidIR("expected a WGMMA program")
    grid = program.grid
    schedule = program.pipeline
    k.line("#if !defined(VX_CFG_EXT_TCU_ENABLE) || !defined(VX_CFG_TCU_WGMMA_ENABLE)")
    k.line('#error "This program requires WGMMA support"')
    k.line("#endif")
    k.line("#ifndef VX_CFG_TCU_TYPE_TFR")
    k.line('#error "Expected TFR arithmetic"')
    k.line("#endif")
    k.line("#if VX_CFG_NUM_THREADS != 8 || defined(VX_CFG_TCU_FEDP2K)")
    k.line('#error "Expected eight lanes and four packed words per K tile"')
    k.line("#endif")
    k.line(f"#ifndef {grid.kind.capability}")
    k.line(f'#error "TCU lacks support for {grid.kind.value}"')
    k.line("#endif")
    with k.scope(f"__kernel void {stage.symbol}(Arguments* __UNIFORM__ args)"):
        k.line("auto* arena = reinterpret_cast<uint8_t*>(args->arena);")
        k.line("auto* local = reinterpret_cast<uint32_t*>(__local_mem());")
        k.let("lmem_base", "csr_read_nv(VX_CSR_LOCAL_MEM_BASE)")
        k.let("lmem_offset", "uint32_t(reinterpret_cast<uintptr_t>(local) - lmem_base)")
        k.line("const uint32_t worker = threadIdx.x;")
        k.let("lane", f"worker % {LANES}u")
        k.let("warp", f"worker / {LANES}u")
        k.line(f"Completion done{{{stage.ordinal}u, Fault::none, 0, 0}};")
        with k.scope(f"for (uint32_t tile = blockIdx.x; tile < {grid.tiles}u; tile += {stage.grid}u)"):
            if k.dtype.integral:
                k.let("item", f"tile * {stage.block}u + worker")
            k.line("++done.work;")
            batch = origins(k, grid, grid.height, grid.width)
            for number in range(grid.width):
                k.line(f"float acc_{number} = 0.0f;")
            for op in schedule.initial:
                _collective(k, op, batch, initial=True)
            k.line("#pragma clang loop unroll(disable)")
            with k.loop("step", grid.depth.count):
                for op in schedule.loop:
                    _collective(k, op, batch, initial=False)
            with _team(k, program.storage.workers.consumers):
                _write(k, batch)
        k.line("record(args, thread(), done);")
