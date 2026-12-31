# SPDX-License-Identifier: Apache-2.0
"""Normalized row kernels with inline residual, affine and quantizer expressions."""

from __future__ import annotations

from ..ir import DType, InvalidIR
from ..norm import Algorithm, Output, Problem
from ..tile.block import LANES
from .emit import Kernel, coordinates, fp32
from .lowp import _codec


def _narrow(expression: str, dtype: DType):
    """Reintroduce the storage rounding of a removed floating edge."""
    if dtype is DType.FP16:
        return f"from_fp16(to_fp16(float({expression})))"
    if dtype is DType.BF16:
        return f"from_bf16(to_bf16(float({expression})))"
    return f"float({expression})"


def _local(feature: str):
    return f"((({feature}) & ~15u) + 2u * (({feature}) & 7u) + ((({feature}) >> 3u) & 1u))"


def _feature(p: Problem):
    return coordinates(p.prefix, "row")+coordinates(p.suffix, "feature")


def _each(k: Kernel):
    p = k.stage.norm.problem
    return k.scope(f"for (uint32_t feature = worker; feature < {p.width}u; "
                   f"feature += {k.stage.norm.grid.workers}u)")


def _barrier(k: Kernel):
    """Prevent jump threading from duplicating a CTA fence under a tail mask.

    The Vortex intrinsic expands to volatile assembly. LLVM can legally
    clone it on each incoming edge when the same condition guards the
    next phase. In a partial warp this would arrive twice, once with
    each disjoint mask. The empty tied operands retain their register
    values but force fresh predicates after the fence.
    """
    p = k.stage.norm.problem
    operands = ["worker", "live"]
    if p.warps > 1 or p.output.packed:
        operands.extend(("warp", "lane"))
    ties = ", ".join(f'"+r"({name})' for name in operands)
    k.line("__syncthreads();")
    k.line(f'__asm__ volatile("" : {ties});')


def _input(k: Kernel):
    p = k.stage.norm.problem
    attrs = k.stage.norm.storage
    index = _feature(p)
    # Unit suffixes have constant coordinates on all input operands.
    parameter = "uint32_t feature" if p.width != 1 else "uint32_t"
    with k.scope(f"const auto load_input = [&]({parameter}) -> float"):
        value = k.values[0].read(index, broadcast=p.source.shape)
        if p.residual:
            other = k.values[1].read(index, broadcast=p.source.shape)
            value = _narrow(f"{value} + {other}", p.source.dtype)
        k.line(f"return {value};")
    k.line(";")
    if attrs.cache.before:
        with k.scope("if (live)"):
            with _each(k):
                k.line(f"cache[{_local('feature')}] = load_input(feature);")
        _barrier(k)
    with k.scope("const auto source = [&](uint32_t feature) -> float"):
        if attrs.cache.before:
            k.line(f"return cache[{_local('feature')}];")
        else:
            k.line("return load_input(feature);")
    k.line(";")


def _xor(k: Kernel, variable: str, distances, *, wide: bool, maximum: bool = False):
    """Exchange the entire FP64 bit pattern before adding either half."""
    for distance in distances:
        with k.scope(""):
            control = f"{distance}, 7, 56"
            if wide:
                k.let("word", f"__builtin_bit_cast(uint64_t, {variable})")
                k.let("low", f"uint32_t(vx_shfl_bfly(uint32_t(word), {control}))")
                k.let("high", f"uint32_t(vx_shfl_bfly(uint32_t(word >> 32u), {control}))")
                k.let("peer", "__builtin_bit_cast(double, (uint64_t(high) << 32u) | uint64_t(low))")
            else:
                k.let("peer", f"as_float(uint32_t(vx_shfl_bfly(bits({variable}), {control})))")
            if maximum:
                k.line(f"{variable} = peer > {variable} ? peer : {variable};")
            else:
                k.line(f"{variable} += peer;")
    # vx_shfl_bfly is marked const. A later lane-zero store alone
    # cannot keep the preceding collectives outside the store mask.
    # Require the result on every participating lane before selecting
    # which lanes publish it or proceed to a partially filled row.
    ties = f'"+f"({variable}), "+r"(worker), "+r"(live)'
    p = k.stage.norm.problem
    if p.warps > 1 or p.output.packed:
        ties += ', "+r"(lane)'
    k.line(f'__asm__ volatile("" : {ties});')


def _sum(k: Kernel, variable: str, *, squares: bool):
    p = k.stage.norm.problem
    ordered = p.algorithm is Algorithm.ORDERED
    wide = p.algorithm is Algorithm.WIDE
    k.line(f"Precision {variable} = 0;")
    with k.scope("if (live && worker == 0u)" if ordered else "if (live)"):
        loop = k.loop("feature", p.width) if ordered else _each(k)
        with loop:
            expression = "Precision(source(feature))"
            if squares:
                k.let("centered", f"{expression} - mean")
                expression = "centered * centered"
            k.line(f"{variable} += {expression};")
    _xor(k, variable, (4, 2, 1), wide=wide)
    if p.warps > 1:
        with k.scope("if (!lane)"):
            k.line(f"exchange[warp] = double({variable});")
        _barrier(k)
        # Replicate the partials across the lane vector so every lane
        # receives the same reduced scalar even for two or four warps.
        k.line(f"{variable} = Precision(exchange[lane % {p.warps}u]);")
        _xor(k, variable, (r for r in (4, 2, 1) if r < p.warps), wide=wide)
        _barrier(k)


def _affine(k: Kernel):
    p = k.stage.norm.problem
    wide = p.algorithm is Algorithm.WIDE
    k.line(f"using Precision = {'double' if wide else 'float'};")
    if p.center:
        _sum(k, "total", squares=False)
        k.let("mean", f"total / Precision({p.width}u)")
    else:
        k.line("const Precision mean = 0;")
    _sum(k, "squares", squares=True)
    root = "sqrt" if wide else "sqrtf"
    k.let("divisor", f"{root}(squares / Precision({p.width}u) + Precision({fp32(p.epsilon)}))")
    with k.scope("const auto normalized = [&](uint32_t feature) -> float"):
        k.line("Precision result = (Precision(source(feature)) - mean) / divisor;")
        param = coordinates(p.suffix, "feature")
        for i, op in enumerate(("*", "+")[:p.affine]):
            value = k.values[p.first_parameter+i]
            k.line(f"result {op}= Precision({value.read(param)});")
        k.line(f"return {_narrow('result', p.source.dtype)};")
    k.line(";")


def _linear(k: Kernel):
    p = k.stage.norm.problem
    index = _feature(p)
    with k.scope("if (live)"):
        with _each(k):
            if p.output is Output.FLOAT:
                k.store("normalized(feature)", index)
            else:
                quantizer = k.values[p.first_scale:]
                scale = quantizer[0].read(index, broadcast=p.source.shape)
                k.let("step", f"check_scale({scale}, done, item)")
                offset = "0" if len(quantizer) == 1 else quantizer[1].read(index, broadcast=p.source.shape)
                k.let("offset", offset)
                lo, hi = k.dtype.bounds
                k.store(f"quantize(normalized(feature), step, offset, {lo}, {hi}, done, item)", index)


def _scale(k: Kernel):
    p = k.stage.norm.problem
    spec = p.blocks
    scale_index = f"row * {k.stage.norm.grid.groups}u + g"
    if p.output is Output.FIXED:
        coords = coordinates(spec.scales.shape, scale_index)
        k.let("factor", k.values[p.first_scale].read(coords, raw=True))
        return
    k.line("float maximum = 0.0f;")
    with k.scope(f"for (uint32_t i = lane; i < {spec.format.group}u; i += {LANES}u)"):
        with k.scope("if (i < count)"):
            k.let("value", "sample(first + i)")
            with k.scope("if (!finite32(value))"):
                k.line("fail(done, item, Fault::nonfinite_cast);")
            k.let("magnitude", "as_float(bits(value) & 0x7fffffffu)")
            k.line("maximum = magnitude > maximum ? magnitude : maximum;")
    _xor(k, "maximum", (4, 2, 1), wide=False, maximum=True)
    k.let("factor", "Codec::choose(maximum)")
    with k.scope("if (!lane)"):
        k.store("factor", (f"{p.bundle.scale_offset}u + {scale_index}",), raw=True)


def _pack(k: Kernel):
    program = k.stage.norm
    p = program.problem
    spec = p.blocks
    group = spec.format.group
    bits = spec.format.bits
    bytes_per_group = group*bits//8
    if program.storage.cache.after:
        with k.scope("if (live)"):
            with _each(k):
                k.line(f"cache[{_local('feature')}] = normalized(feature);")
        _barrier(k)
        with k.scope("const auto sample = [&](uint32_t feature) -> float"):
            k.line(f"return cache[{_local('feature')}];")
        k.line(";")
    else:
        k.line("const auto& sample = normalized;")
    k.line(f"using Codec = {_codec(spec.format)};")
    if p.bundle and p.bundle.padding:
        with k.scope("if (row == 0u)"):
            with k.scope(f"for (uint32_t i = worker; i < {p.bundle.padding}u; i += {program.grid.workers}u)"):
                k.store("0u", (f"{spec.values.nbytes}u + i",), raw=True)
    with k.scope("if (live)"):
        with k.scope(f"for (uint32_t g = warp; g < {program.grid.groups}u; g += {p.warps}u)"):
            k.let("line", f"g / {spec.groups}u")
            k.let("group", f"g % {spec.groups}u")
            k.let("first", f"line * {spec.length}u + group * {group}u")
            k.let("left", f"{spec.length}u - group * {group}u")
            k.let("count", f"left < {group}u ? left : {group}u")
            _scale(k)
            k.let("bytes", f"(count * {bits}u + 7u) / 8u")
            base = f"(row * {p.lines}u + line) * {spec.width}u + group * {bytes_per_group}u"
            with k.scope(f"for (uint32_t b = lane; b < bytes; b += {LANES}u)"):
                k.let("i", f"b * 8u / {bits}u")
                k.line("uint32_t bits0 = Codec::encode(sample(first + i), factor, done, item);")
                if bits != 8:
                    with k.scope("if (i + 1u < count)"):
                        k.line(f"bits0 |= Codec::encode(sample(first + i + 1u), factor, done, item) << {bits}u;")
                coords = coordinates(k.shape, f"{base} + b")
                k.store(f"uint8_t(bits0 >> (b * 8u % {bits}u))", coords, raw=True)


def emit(k: Kernel):
    stage = k.stage
    if stage.norm is None:
        raise InvalidIR("expected a normalization program")
    program = stage.norm
    grid = program.grid
    storage = program.storage
    p = grid.problem
    k.line("#if VX_CFG_NUM_THREADS != 8")
    k.line('#error "Row reductions require eight lanes"')
    k.line("#endif")
    with k.scope(f"__kernel void {stage.symbol}(Arguments* __UNIFORM__ args)"):
        k.line("auto* arena = reinterpret_cast<uint8_t*>(args->arena);")
        k.line(f"Completion done{{{stage.ordinal}u, Fault::none, 0, 0}};")
        k.let("thread_index", "uint32_t(threadIdx.x)")
        k.let("team", f"thread_index / {grid.workers}u")
        k.line(f"uint32_t worker = thread_index % {grid.workers}u;")
        if p.warps > 1 or p.output.packed:
            k.line(f"uint32_t warp = worker / {LANES}u;")
            k.line(f"uint32_t lane = worker % {LANES}u;")
        if storage.exchange_bytes:
            k.line(f"auto* exchange = reinterpret_cast<volatile double*>(__local_mem()) + team * {p.warps}u;")
        if storage.stride:
            offset = f"{storage.base//4}u + team * {storage.stride//4}u"
            k.line(f"auto* cache = reinterpret_cast<volatile float*>(__local_mem()) + {offset};")
        k.line("#pragma clang loop unroll(disable)")
        with k.scope(f"for (uint32_t tile = blockIdx.x; tile < {grid.tiles}u; tile += {stage.grid}u)"):
            if p.output is not Output.FLOAT:
                k.let("item", f"tile * {grid.block}u + thread_index")
            k.line("++done.work;")
            k.let("row", f"tile * {grid.teams}u + team")
            k.line(f"uint32_t live = row < {p.rows}u;")
            _input(k)
            _affine(k)
            if p.output.packed:
                _pack(k)
            else:
                _linear(k)
            if storage.stride:
                _barrier(k)
        k.line("record(args, thread(), done);")
