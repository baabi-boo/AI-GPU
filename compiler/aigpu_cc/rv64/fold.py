# SPDX-License-Identifier: Apache-2.0
"""Cooperative reductions over discontiguous TensorIR rows on eight-lane Vortex."""

from __future__ import annotations

from ..fold import EXTREMA, LOGICAL, Problem, SELECTION
from ..ir import InvalidIR
from .emit import Kernel, coordinates


_SCALAR = {"i64": "int64_t", "u32": "uint32_t", "i32": "int32_t", "fp64": "double", "fp32": "float"}


def _input(p: Problem, position: str):
    batch = iter(coordinates(p.batch, "row"))
    window = iter(coordinates(p.window, position))
    return tuple(next(window if i in p.axes else batch) for i in range(p.source.rank))


def _output(p: Problem):
    if p.kind == "topk_indices":
        axis, = p.axes
        free = coordinates(p.batch, "row")
        return (*free[:axis], "rank", *free[axis:])
    return coordinates(p.output.shape, "row")


def _preference(k: Kernel, p: Problem):
    """Use one total order at every level, including the sequential fold inside a lane."""
    compare = ">" if p.largest else "<"
    tie = "<" if p.stable_first else ">"
    with k.scope("const auto take = [](Value a, uint32_t i, Value b, uint32_t j) -> bool"):
        k.line(f"if (j == {p.width}u) return false;")
        k.line(f"if (i == {p.width}u) return true;")
        if p.source.dtype.floating:
            k.line("if (nan32(b)) return !nan32(a) || j < i;")
            k.line("if (nan32(a)) return false;")
        k.line(f"return b {compare} a || (b == a && j {tie} i);")
    k.line(";")


def _accumulate(k: Kernel, value: str, position: str):
    if k.kind in SELECTION:
        with k.scope(f"if (take(total, chosen, {value}, {position}))"):
            k.line(f"total = {value};")
            k.line(f"chosen = {position};")
    elif k.kind in LOGICAL:
        op = "&" if k.kind == "all" else "|"
        k.line(f"total {op}= {value};")
    else:
        k.line(f"total += {value};")


def _local(k: Kernel, centered: bool):
    grid = k.stage.fold.grid
    p = grid.problem
    k.line(f"Value total = {int(p.kind == 'all')};")
    if p.kind in SELECTION:
        k.line(f"uint32_t chosen = {p.width}u;")
    with k.scope("if (live)"):
        with k.scope(f"for (uint32_t start = worker * {grid.chunk}u; "
                     f"start < {p.width}u; start += {grid.stride}u)"):
            with k.scope(f"for (uint32_t j = start; j < start + {grid.chunk}u && j < {p.width}u; ++j)"):
                value = k.values[0].read(_input(p, "j"))
                k.let("sample", f"Value({value})")
                if p.kind == "topk_indices":
                    if p.source.dtype.floating:
                        with k.scope("if (nan32(sample))"):
                            k.line("fail(done, item, Fault::unordered);")
                    after = "<" if p.largest else ">"
                    with k.scope(f"if (!rank || sample {after} prior || "
                                 "(sample == prior && j > prior_index))"):
                        _accumulate(k, "sample", "j")
                elif centered:
                    k.let("delta", "sample - mean")
                    # Keep multiplication and addition separate in both precisions.
                    k.line("Value square = delta * delta;")
                    k.line('__asm__ volatile("" : "+f"(square));')
                    _accumulate(k, "square", "j")
                else:
                    _accumulate(k, "sample", "j")


def _barrier(k: Kernel):
    # The next phase must start with the full CTA mask. A tied output
    # breaks jump threading across the fence under lane-zero and live tests.
    k.line("__syncthreads();")
    k.line('__asm__ volatile("" : "+r"(worker), "+r"(live), "+r"(warp), "+r"(lane));')


def _require(k: Kernel):
    # Require the whole all-reduce on every lane even when only a
    # leader writes its result. This also protects the last iteration
    # of a top-k loop, where the previous value is no longer needed.
    program = k.stage.fold
    typ = "f" if program.precision in ("fp32", "fp64") else "r"
    operands = [f'"+{typ}"(total)', '"+r"(live)', '"+r"(worker)']
    if program.exchange.index_bytes:
        operands.append('"+r"(chosen)')
    if program.exchange.slots:
        operands.append('"+r"(lane)')
    k.line('__asm__ volatile("" : ' + ", ".join(operands) + ");")


def _butterfly(k: Kernel, distances):
    exchange = k.stage.fold.exchange
    for distance in distances:
        with k.scope(""):
            if exchange.value_bytes == 8:
                k.let("word", "__builtin_bit_cast(uint64_t, total)")
                k.let("lo", f"shuffle(uint32_t(word), {distance}u)")
                k.let("hi", f"shuffle(uint32_t(word >> 32), {distance}u)")
                k.let("peer", "__builtin_bit_cast(Value, (uint64_t(hi) << 32u) | uint64_t(lo))")
            else:
                k.let("word", "__builtin_bit_cast(uint32_t, total)")
                k.let("peer", f"__builtin_bit_cast(Value, shuffle(word, {distance}u))")
            if exchange.index_bytes:
                k.let("index", f"shuffle(chosen, {distance}u)")
            _accumulate(k, "peer", "index")
    _require(k)


def _reduce(k: Kernel, *, centered=False):
    program = k.stage.fold
    grid = program.grid
    _local(k, centered)
    _require(k)
    _butterfly(k, (4, 2, 1))
    if program.exchange.slots:
        with k.scope("if (!lane)"):
            k.line("partials[warp] = total;")
            if program.exchange.index_bytes:
                k.line("indices[warp] = chosen;")
        _barrier(k)
        # Replicate the warp leaders across every warp. The low
        # log2(warps) bits then select a complete set of partials.
        k.line(f"total = partials[lane % {grid.warps}u];")
        if program.exchange.index_bytes:
            k.line(f"chosen = indices[lane % {grid.warps}u];")
        _butterfly(k, grid.distances)
        _barrier(k)


def _work(k: Kernel, p: Problem):
    output = _output(p)
    if p.kind == "topk_indices":
        k.line("Value prior = 0;")
        k.line("uint32_t prior_index = 0;")
        k.line("#pragma clang loop unroll(disable)")
        with k.loop("rank", p.columns):
            _reduce(k)
            with k.scope("if (live && !worker)"):
                k.store("chosen", output, raw=True)
            k.line("prior = total;")
            k.line("prior_index = chosen;")
        return
    centered = p.kind == "variance"
    if centered:
        k.line("Value mean;")
        with k.scope(""):
            _reduce(k)
            k.line(f"mean = total / Value({p.width}u);")
    _reduce(k, centered=centered)
    with k.scope("if (live && !worker)"):
        if p.kind in EXTREMA:
            # Re-read the selected word to preserve the NaN payload
            # and the sign of zero through FP16/BF16 conversions.
            k.store(k.values[0].read(_input(p, "chosen"), raw=True), output, raw=True)
        elif p.kind in SELECTION:
            k.store("chosen", output, raw=True)
        elif p.kind in ("mean", "variance"):
            k.store(f"float(total / Value({p.width-p.adjustment}u))", output)
        else:
            k.store("total", output)


def emit(k: Kernel):
    stage = k.stage
    if stage.fold is None:
        raise InvalidIR("expected a cooperative fold")
    program = stage.fold
    p, grid, exchange = program.problem, program.grid, program.exchange
    k.line("#if VX_CFG_NUM_THREADS != 8")
    k.line('#error "Butterfly reduction requires eight lanes"')
    k.line("#endif")
    with k.scope(f"__kernel void {stage.symbol}(Arguments* __UNIFORM__ args)"):
        k.line("auto* arena = reinterpret_cast<uint8_t*>(args->arena);")
        k.line(f"Completion done{{{stage.ordinal}u, Fault::none, 0, 0}};")
        k.line(f"using Value = {_SCALAR[program.precision]};")
        # Use the encoding of vx_shfl_bfly with a volatile invocation
        # per word, independent of the const attribute on the intrinsic.
        with k.scope("const auto shuffle = [](uint32_t word, uint32_t distance) -> uint32_t"):
            k.line("size_t out;")
            k.let("code", "size_t((56u << 12u) | (7u << 6u) | distance)")
            k.line('__asm__ volatile(".insn r %1, 6, 1, %0, %2, %3" : "=r"(out) : '
                   '"i"(RISCV_CUSTOM0), "r"(size_t(word)), "r"(code) : "memory");')
            k.line("return uint32_t(out);")
        k.line(";")
        if p.kind in SELECTION:
            _preference(k, p)
        k.let("tid", "uint32_t(threadIdx.x)")
        k.let("team", f"tid / {grid.workers}u")
        k.line(f"uint32_t worker = tid % {grid.workers}u;")
        if exchange.slots:
            k.line("uint32_t warp = worker / 8u;")
            k.line("uint32_t lane = worker % 8u;")
            k.line(f"auto* partials = reinterpret_cast<volatile Value*>(__local_mem()) + team * {grid.warps}u;")
            if exchange.index_bytes:
                k.line("auto* indices = reinterpret_cast<volatile uint32_t*>(__local_mem())"
                       f" + {exchange.index_offset//4}u + team * {grid.warps}u;")
        k.line("#pragma clang loop unroll(disable)")
        with k.scope(f"for (uint32_t tile = blockIdx.x; tile < {grid.tiles}u; tile += {stage.grid}u)"):
            if p.checked_store or (p.kind == "topk_indices" and p.source.dtype.floating):
                k.let("item", f"tile * {grid.block_size}u + tid")
            k.line("++done.work;")
            k.let("row", f"tile * {grid.teams}u + team")
            k.line(f"uint32_t live = row < {p.rows}u;")
            _work(k, p)
        k.line("record(args, thread(), done);")
