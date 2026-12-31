# SPDX-License-Identifier: Apache-2.0
"""Emit producer loops and fused sparse metadata/matrix bundles for the B2 tile."""

from __future__ import annotations

from contextlib import nullcontext

from ..ir import InvalidIR
from ..rv64x.matrix import Role
from ..sparse import Panel, Program
from ..sparse.instruction import issue_instruction
from .elementwise import activation
from .emit import Kernel, constrain
from .tiled import origins


def _slot(panel: Panel, line, group):
    shift = f"((({line}) >> 1u) * 2u)" if panel.role is Role.A else f"(({line}) * 4u)"
    return f"(({line}) * {panel.groups}u + (({group}) ^ ({shift} & {panel.groups-1}u)))"


def _base(program, step):
    storage = program.storage
    if storage.slots == 1:
        return "local"
    return f"local + ((({step}) & 1u) * {storage.stride//4}u)"


def _word(k: Kernel, panel: Panel, batch, line, group, step):
    p = k.stage.sparse.problem
    src = k.values[panel.port]
    shape = (*p.batch, *src.spec.shape[-2:])
    lhs = panel.role is Role.A
    lines = p.m if lhs else p.n
    width = p.geometry.width if lhs else p.k
    size = p.kind.packing
    depth = size*panel.groups
    origin = "origin_m" if lhs else "origin_n"
    row = f"({origin} + ({line}))"
    start = f"(({step}) * {depth}u + ({group}) * {size}u)"

    def coordinate(offset):
        if lhs or p.transpose_b:
            return (*batch, row, offset)
        return (*batch, offset, row)

    if panel.word_access:
        if src.offset % 4:
            raise InvalidIR("sparse word fetch requires a four-byte aligned arena binding")
        pos = src.element(coordinate(start), broadcast=shape)
        value = f"read<uint32_t>({src.pointer}, ({pos}) / {size}u)"
        return f"({row} < {lines}u && {start} < {width}u ? {value} : 0u)"
    parts = []
    for i in range(size):
        offset = f"({start} + {i}u)"
        value = src.read(coordinate(offset), broadcast=shape, raw=True)
        code = f"uint32_t({offset} < {width}u ? {value} : 0u)"
        parts.append(f"({code} << {i*p.kind.input.bits}u)" if i else code)
    return f"({row} < {lines}u ? ({' | '.join(parts)}) : 0u)"


def _selectors(k: Kernel, step, batch):
    """Pack one eight-word packet per row warp.

    Each word holds eight nibbles. For halves a nibble spans the low
    and high candidates of one pair. For bytes each nibble is an entire
    candidate word. Fill out-of-domain positions with legal zero pairs.
    """
    program = k.stage.sparse
    p = program.problem
    storage = program.storage
    size = p.kind.packing
    workers = program.grid.writers
    shape = (*p.batch, *p.inputs[1].shape[-2:])
    with k.scope(f"for (uint32_t i = writer; i < {storage.metadata_words}u; i += {workers.thread_count}u)"):
        k.let("selector_lane", "i % 8u")
        k.line("uint32_t packet = 0;")
        with k.scope(f"if (selector_lane < {p.kind.depth//4}u)"):
            k.let("row0", f"origin_m + (i / 8u) * 8u + (i % 4u / 2u) * 4u + (i % 8u / 4u) * {8//size}u")
            k.let("group0", f"({step}) * {2*size}u + (i % 2u) * {size}u")
            k.line("#pragma clang loop unroll(disable)")
            with k.loop("digit", 8):
                k.let("row", f"row0 + digit / {size}u")
                k.let("group", f"group0 + digit % {size}u")
                k.line("uint32_t mask = 3;")
                with k.scope(f"if (row < {p.m}u && group < {p.geometry.groups}u)"):
                    k.line("mask = "+k.values[1].read((*batch, "row", "group"), broadcast=shape, raw=True)+";")
                    checks = ["mask != 3u && mask != 5u && mask != 6u && mask != 9u && mask != 10u && mask != 12u"]
                    if p.geometry.final < 4:
                        last = "mask != 3u" if p.geometry.final <= 2 else "mask > 6u"
                        checks.append(f"group == {p.geometry.groups-1}u && {last}")
                    with k.scope("if ("+" || ".join(f"({test})" for test in checks)+")"):
                        k.line("fail(done, item, Fault::invalid_packing);")
                        # A malformed pair must never reach a tensor-core gather.
                        # A failed completion prevents publication of the result.
                        k.line("mask = 3u;")
                if size == 2:
                    k.let("base_bit", "(digit / 2u) * 8u + (digit % 2u) * 2u")
                    k.line("packet |= ((mask & 3u) | ((mask & 12u) << 2u)) << base_bit;")
                else:
                    k.let("base_bit", "(digit / 4u) * 16u + (digit % 2u) * 8u + ((digit % 4u) / 2u) * 4u")
                    k.line("packet |= mask << base_bit;")
        k.line("slot[i] = packet;")


def _copy(k: Kernel, step, batch):
    program = k.stage.sparse
    storage = program.storage
    team = program.grid.writers
    header = f"if (warp >= {team.first}u)" if team.first else ""
    with k.scope(header):
        k.let("writer", f"worker - {team.threads.start}u")
        k.line(f"auto* slot = {_base(program, step)};")
        _selectors(k, step, batch)
        for panel in storage.panels:
            if panel.staged:
                with k.scope(f"for (uint32_t i = writer; i < {panel.size}u; i += {team.thread_count}u)"):
                    k.let("line", f"i / {panel.groups}u")
                    k.let("group", f"i % {panel.groups}u")
                    k.let("address", f"{storage.offset(panel)//4}u + {_slot(panel, 'line', 'group')}")
                    value = _word(k, panel, batch, "line", "group", step)
                    k.line(f"slot[address] = {value};")


def _consumer(k: Kernel):
    g = k.stage.sparse.grid
    return k.scope(f"if (warp < {g.consumers.end}u)") if g.producers else nullcontext()


def _fragment(k: Kernel, panel, batch):
    storage = k.stage.sparse.storage
    a = panel.role is Role.A
    per_line = 2 if a else 4
    origin = "warp_m" if a else "warp_n"
    for index in range(panel.groups):
        line, group = panel.location(0, index)
        i = f"{origin} + lane / {per_line}u + {line}u"
        j = f"lane % {per_line}u + {group}u"
        if panel.staged:
            word = f"source[{storage.offset(panel)//4}u + {_slot(panel, i, j)}]"
        else:
            word = _word(k, panel, batch, i, j, "step")
        k.let(f"{panel.name}_{index}", f"as_float({word})")


def _matrix(k: Kernel, batch):
    program = k.stage.sparse
    with _consumer(k):
        k.line(f"auto* source = {_base(program, 'step')};")
        k.let("metadata", "reinterpret_cast<uintptr_t>(source + warp_m)")
        for panel in program.storage.panels:
            _fragment(k, panel, batch)
        for line in issue_instruction(program.instruction):
            k.line(line)


def _store(k: Kernel, batch):
    p = k.stage.sparse.problem
    with _consumer(k):
        for i in range(8):
            with k.scope(""):
                k.let("m", f"origin_m + warp_m + lane / 2u + {i//4*4}u")
                k.let("n", f"origin_n + warp_n + lane % 2u + {i%4*2}u")
                with k.scope(f"if (m < {p.m}u && n < {p.n}u)"):
                    index = (*batch, "n", "m") if p.transpose_out else (*batch, "m", "n")
                    value = f"acc_{i}" if k.dtype.floating else f"int64_t(int32_t(bits(acc_{i})))"
                    if p.bias is not None:
                        value += " + "+k.values[3].read(index, broadcast=k.shape)
                        if k.dtype.integral:
                            value = constrain(value, k.dtype)
                    k.let("value", value)
                    k.store(activation(p.activation, "value", k.dtype), index)


def _fence(k):
    k.line("__syncthreads();")
    k.line('__asm__ volatile("" : "+r"(worker), "+r"(warp));')


def emit(k: Kernel):
    stage = k.stage
    program = stage.sparse
    if type(program) is not Program:
        raise InvalidIR("expected a sparse WMMA schedule")
    grid = program.grid
    k.line("#if !defined(VX_CFG_EXT_TCU_ENABLE) || VX_CFG_NUM_THREADS != 8 || !defined(VX_CFG_TCU_TYPE_TFR)")
    k.line('#error "Sparse matrix entry requires the eight-lane TFR unit"')
    k.line("#endif")
    k.line(f"#if !defined(VX_CFG_TCU_SPARSE_ENABLE) || !defined({grid.kind.capability})")
    k.line('#error "Requested two-of-four input format is unavailable"')
    k.line("#endif")
    with k.scope(f"__kernel void {stage.symbol}(Arguments* __UNIFORM__ args)"):
        k.line("auto* arena = reinterpret_cast<uint8_t*>(args->arena);")
        k.line("auto* local = reinterpret_cast<volatile uint32_t*>(__local_mem());")
        k.line("uint32_t worker = threadIdx.x;")
        k.line("uint32_t warp = worker / 8u;")
        k.let("lane", "worker % 8u")
        k.let("warp_m", f"warp / {grid.rectangle.columns}u * 8u")
        k.let("warp_n", f"warp % {grid.rectangle.columns}u * 8u")
        k.line(f"Completion done{{{stage.ordinal}u, Fault::none, 0, 0}};")
        k.line("#pragma clang loop unroll(disable)")
        with k.scope(f"for (uint32_t tile = blockIdx.x; tile < {grid.tiles}u; tile += {grid.blocks}u)"):
            k.line("++done.work;")
            k.let("item", f"tile * {stage.block}u + worker")
            batch = tuple(origins(k, grid, grid.rows.tile, grid.columns.tile).values())
            for i in range(8):
                k.line(f"float acc_{i} = 0.0f;")
            if program.storage.slots == 2:
                _copy(k, "0u", batch)
                _fence(k)
            k.line("#pragma clang loop unroll(disable)")
            with k.loop("step", grid.depth.count):
                if program.storage.slots == 2:
                    with k.scope(f"if (step+1u < {grid.depth.count}u)"):
                        _copy(k, "step+1u", batch)
                else:
                    _copy(k, "step", batch)
                    _fence(k)
                _matrix(k, batch)
                _fence(k)
            _store(k, batch)
        k.line("record(args, thread(), done);")
