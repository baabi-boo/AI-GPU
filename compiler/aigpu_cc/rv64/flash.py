# SPDX-License-Identifier: Apache-2.0
"""Lower online attention to Vortex warp shuffles and cooperative LMEM traffic."""

from __future__ import annotations

from ..flash import Operand, Panel
from ..ir import DType, InvalidIR
from ..tile.block import LANES
from .emit import Kernel, fp32
from .tiled import tile_origins


def _origins(k: Kernel):
    program = k.stage.flash
    grid, p = program.grid, program.problem
    shape = grid.shape
    tile_origins(k, grid, shape.queries, shape.channels)
    k.let("group", f"tile / {grid.plane}u")
    k.let("batch_kv", f"group / {grid.heads.count}u")
    k.let("batch", f"batch_kv / {p.kv_heads}u")
    k.let("kv", f"batch_kv % {p.kv_heads}u")
    k.let("head0", f"kv * {p.group}u + group % {grid.heads.count}u * {shape.heads}u")
    k.let("head", f"head0 + warp / {shape.queries}u")
    k.let("query", f"origin_m + warp % {shape.queries}u")
    k.let("live", f"warp < {shape.consumers}u && head < (kv + 1u) * {p.group}u && query < {p.queries}u")
    if p.left >= 0 or p.right >= 0:
        k.let("center", f"int64_t(query) + ({p.align})")


def _index(panel: Panel, row: str, column: str):
    """FP32 scalar index within one bank-rotated panel."""
    linear = f"(({row}) * {panel.columns}u + ({column}))"
    bank = f"((({row}) ^ ({column})) & {LANES-1}u)"
    return f"(({linear} & ~15u) + 2u * {bank} + (({linear} >> 3u) & 1u))"


def _base(k: Kernel, operand: Operand, step: str):
    storage = k.stage.flash.storage
    first = storage.base(operand, 0)//4
    if storage.slots == 1:
        return f"local + {first}u"
    return f"local + {first}u + (({step}) % {storage.slots}u) * {storage.stride//4}u"


def _copy(k: Kernel, step: str):
    program = k.stage.flash
    p = program.problem
    storage = program.storage
    for panel in storage.panels:
        team = storage.job(panel.operand).writers
        start, end = team.threads.start, team.threads.stop
        with k.scope(f"if (worker >= {start}u && worker < {end}u)"):
            k.line(f"auto* target = {_base(k, panel.operand, step)};")
            with k.scope(f"for (uint32_t offset = worker - {start}u; offset < {panel.words}u; "
                         f"offset += {team.thread_count}u)"):
                if panel.down:
                    k.let("row", f"offset % {panel.rows}u")
                    k.let("col", f"offset / {panel.rows}u")
                else:
                    k.let("row", f"offset / {panel.columns}u")
                    k.let("col", f"offset % {panel.columns}u")
                k.let("key", f"({step}) * {panel.rows}u + row")
                if panel.operand is Operand.KEY:
                    src, width = k.values[1], p.width
                    k.let("feature", "col")
                else:
                    src, width = k.values[2], p.channels
                    k.let("feature", "origin_n + col")
                k.let("valid", f"key < {p.keys}u && feature < {width}u")
                read = src.read(("batch", "kv", "key", "feature"))
                index = _index(panel, "row", "col")
                k.line(f"target[{index}] = valid ? {read} : 0.0f;")


def _queries(k: Kernel):
    g = k.stage.flash.grid
    k.line(f"float features[{g.chunks}];")
    with k.loop("chunk", g.chunks):
        k.let("feature", f"chunk * {LANES}u + lane")
        read = k.values[0].read(("batch", "head", "query", "feature"))
        k.line(f"features[chunk] = live && feature < {g.problem.width}u ? {read} : 0.0f;")
    k.line("float peak = -INFINITY;")
    k.line("double mass = 0.0;")
    k.line(f"double values[{g.shape.registers}] = {{}};")


def _score(k: Kernel):
    program = k.stage.flash
    p = program.problem
    k.line("float dot = 0.0f;")
    with k.loop("chunk", program.grid.chunks):
        index = _index(program.storage.key, "row", f"chunk * {LANES}u + lane")
        k.line(f"dot += features[chunk] * keys[{index}];")
    for distance in (4, 2, 1):
        k.line(f"dot += as_float(uint32_t(vx_shfl_bfly(bits(dot), {distance}, 7, 56)));")
    k.line(f"float score = dot * {fp32(p.scale)};")
    checks = []
    if p.left >= 0:
        checks.append(f"int64_t(key) >= center - {p.left}")
    if p.right >= 0:
        checks.append(f"int64_t(key) <= center + {p.right}")
    if p.mask:
        mask = k.values[3].read(("batch", "head", "query", "key"), broadcast=p.score_shape)
        k.let("mask", mask)
        if p.mask.dtype is DType.BOOL:
            checks.append("mask")
        else:
            k.line("score += mask;")
    if checks:
        k.line(f"score = {' && '.join(checks)} ? score : -INFINITY;")


def _update(k: Kernel):
    """Rescale the online sum before adding one key.

    A finite weighted mean can temporarily exceed the FP32 range. Keep
    the unnormalized accumulators and exponential arguments in FP64.
    NaNs and positive infinities poison the row unless masked out.
    """
    program = k.stage.flash
    k.line("double rescale = 1.0;")
    k.line("double weight = 0.0;")
    with k.scope("if (finite32(score))"):
        with k.scope("if (score > peak)"):
            k.line("rescale = peak == -INFINITY ? 0.0 : exp(double(peak) - double(score));")
            k.line("peak = score;")
            k.line("weight = 1.0;")
        with k.scope("else"):
            k.line("weight = exp(double(score) - double(peak));")
    with k.scope("else if (score != -INFINITY)"):
        k.line("weight = NAN;")
    k.line("mass = mass * rescale + weight;")
    with k.loop("slot", program.grid.shape.registers):
        index = _index(program.storage.value, "row", f"slot * {LANES}u + lane")
        k.line(f"values[slot] = values[slot] * rescale + weight * double(payload[{index}]);")


def _consume(k: Kernel):
    program = k.stage.flash
    with k.scope("if (live)"):
        k.line(f"const auto* keys = {_base(k, Operand.KEY, 'step')};")
        k.line(f"const auto* payload = {_base(k, Operand.VALUE, 'step')};")
        rows = program.grid.shape.keys
        k.line("#pragma clang loop unroll(disable)")
        with k.loop("row", rows):
            k.let("key", f"step * {rows}u + row")
            with k.scope(f"if (key < {program.problem.keys}u)"):
                _score(k)
                _update(k)


def _stream(k: Kernel):
    pipeline = k.stage.flash.pipeline
    if pipeline.preload:
        with k.loop("initial", pipeline.preload):
            _copy(k, "initial")
        k.line("__syncthreads();")
    k.line("#pragma clang loop unroll(disable)")
    with k.loop("step", pipeline.count):
        if pipeline.slots == 1:
            _copy(k, "step")
            k.line("__syncthreads();")
        elif pipeline.preload < pipeline.count:
            k.let("upcoming", f"step + {pipeline.slots-1}u")
            with k.scope(f"if (upcoming < {pipeline.count}u)"):
                _copy(k, "upcoming")
        _consume(k)
        k.line("__syncthreads();")


def _output(k: Kernel):
    program = k.stage.flash
    with k.scope("if (live)"):
        if program.problem.allow_empty:
            k.let("denominator", "mass == 0.0 ? 1.0 : mass")
        else:
            k.let("denominator", "mass")
        with k.loop("slot", program.grid.shape.registers):
            k.let("channel", f"origin_n + slot * {LANES}u + lane")
            with k.scope(f"if (channel < {program.problem.channels}u)"):
                k.store("float(values[slot] / denominator)", ("batch", "head", "query", "channel"))


def emit(k: Kernel):
    stage = k.stage
    if stage.flash is None:
        raise InvalidIR("expected an online attention stage")
    k.line("#if VX_CFG_NUM_THREADS != 8")
    k.line('#error "Online attention requires eight lanes"')
    k.line("#endif")
    with k.scope(f"__kernel void {stage.symbol}(Arguments* __UNIFORM__ args)"):
        k.line("auto* arena = reinterpret_cast<uint8_t*>(args->arena);")
        k.line("auto* local = reinterpret_cast<float*>(__local_mem());")
        k.line("const uint32_t worker = threadIdx.x;")
        k.let("lane", f"worker % {LANES}u")
        k.let("warp", f"worker / {LANES}u")
        k.line(f"Completion done{{{stage.ordinal}u, Fault::none, 0, 0}};")
        count = stage.flash.grid.tiles
        with k.scope(f"for (uint32_t tile = blockIdx.x; tile < {count}u; tile += {stage.grid}u)"):
            k.line("++done.work;")
            _origins(k)
            _queries(k)
            _stream(k)
            _output(k)
        k.line("record(args, thread(), done);")
