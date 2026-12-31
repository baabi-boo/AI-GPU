# SPDX-License-Identifier: Apache-2.0
"""One CTA per expert output stripe, without materialized gathers or route logits."""

from __future__ import annotations

from ..ir import DType, InvalidIR
from ..moe import Router
from .elementwise import activation
from .emit import Kernel
from .norm import _narrow


def _barrier(k: Kernel):
    # Keep the barrier converged through both the masked output tail and
    # the shorter final hidden band. A new predicate after each barrier
    # prevents LLVM from duplicating the same fence into two SIMT branches.
    k.line("__syncthreads();")
    k.line('__asm__ volatile("" : "+r"(worker));')


def _publish(k: Kernel, logical: str):
    p = k.stage.moe.problem
    if p.mapped:
        value = k.values[p.mapping].read((logical,))
        k.line(f"experts[r] = index_of({value}, {p.resident}u, done, item);")
    else:
        k.line(f"experts[r] = {logical};")


def _routing(k: Kernel):
    p = k.stage.moe.problem
    table = k.values[p.first_route]
    if p.router is Router.EXTERNAL:
        with k.loop("r", p.k):
            indices = table.read(("token", "r"))
            weight = k.values[p.first_route+1].read(("token", "r"))
            k.let("logical", f"index_of({indices}, {p.experts}u, done, item)")
            _publish(k, "logical")
            k.line(f"weights[r] = {weight};")
        return
    score = table.read(("token", "j"))
    k.line(f"float selected[{p.k}];")
    k.line("float previous = 0;")
    k.line("uint32_t last = 0;")
    with k.loop("r", p.k):
        k.line("float best = 0;")
        k.line("uint32_t expert = 0;")
        k.line("bool found = false;")
        with k.loop("j", p.experts):
            k.let("candidate", score)
            with k.scope("if (nan32(candidate))"):
                k.line("fail(done, item, Fault::unordered);")
            k.let("after", "r == 0u || candidate < previous || (candidate == previous && j > last)")
            with k.scope("if (after && (!found || candidate > best))"):
                k.line("expert = j;")
                k.line("best = candidate;")
                k.line("found = true;")
        with k.scope("if (!found)"):
            k.line("fail(done, item, Fault::unordered);")
        k.line("previous = best;")
        k.line("last = expert;")
        _publish(k, "expert")
        k.line("selected[r] = best;")
    k.line("float sum = 0;")
    if p.router is Router.FULL:
        with k.loop("j", p.experts):
            k.line(f"sum += expf({score} - selected[0]);")
    else:
        with k.loop("j", p.k):
            k.line("sum += expf(selected[j] - selected[0]);")
    with k.loop("r", p.k):
        k.line("weights[r] = expf(selected[r] - selected[0]) / sum;")


def _setup(k: Kernel):
    program = k.stage.moe
    p, g = program.problem, program.grid
    if program.storage.cache_tokens:
        cached = k.values[0].read(("token", "h"))
        with k.scope(f"for (uint32_t h = worker; h < {p.width}u; h += {g.block}u)"):
            k.line(f"cache[h] = {cached};")
    with k.scope("if (!worker)"):
        _routing(k)
    _barrier(k)


def _project(k: Kernel):
    program = k.stage.moe
    p, g = program.problem, program.grid
    with k.scope(f"for (uint32_t j = worker; j < count; j += {g.block}u)"):
        k.let("feature", "offset + j")
        k.line("float up = 0;")
        if p.gated:
            k.line("float gate = 0;")
        with k.loop("h", p.width):
            index = ("expert", "h", "feature")
            value = "cache[h]" if program.storage.cache_tokens else k.values[0].read(("token", "h"))
            k.let("x", value)
            k.line(f"up += x * {k.values[1].read(index)};")
            if p.gated:
                k.line(f"gate += x * {k.values[3].read(index)};")
        expr = activation(p.activation, "gate" if p.gated else "up", DType.FP32)
        if p.gated:
            expr += " * up"
        k.line(f"features[j] = {_narrow(expr, p.inputs[2].dtype)};")
    _barrier(k)


def _contract(k: Kernel):
    program = k.stage.moe
    p, g = program.problem, program.grid
    # The first column decides whether this lane owns any output.
    # Every active lane reads each shared feature only once.
    with k.scope(f"if (first + worker < {p.outputs}u)"):
        with k.scope("for (uint32_t j = 0u; j < count; ++j)"):
            k.let("value", "features[j]")
            for slot in range(g.columns):
                column = f"first + worker + {slot*g.block}u"
                with k.scope(f"if ({column} < {p.outputs}u)"):
                    coeff = k.values[2].read(("expert", "offset + j", column))
                    k.line(f"projected_{slot} += value * {coeff};")
    # The final release also separates route-table and token-cache use
    # from their next population in a persistent block.
    _barrier(k)


def _combine(k: Kernel):
    p, g = k.stage.moe.problem, k.stage.moe.grid
    for slot in range(g.columns):
        k.line(f"float output_{slot} = 0;")
    k.line("#pragma clang loop unroll(disable)")
    with k.loop("rank", p.k):
        k.let("expert", "experts[rank]")
        k.let("weight", "weights[rank]")
        for slot in range(g.columns):
            k.line(f"float projected_{slot} = 0;")
        k.line("#pragma clang loop unroll(disable)")
        with k.loop("band", g.bands):
            k.let("offset", f"band * {g.hidden_tile}u")
            k.let("left", f"{p.hidden}u - offset")
            k.let("count", f"left < {g.hidden_tile}u ? left : {g.hidden_tile}u")
            _project(k)
            _contract(k)
        for slot in range(g.columns):
            k.line(f"output_{slot} += projected_{slot} * weight;")
    for slot in range(g.columns):
        column = f"first + worker + {slot*g.block}u"
        with k.scope(f"if ({column} < {p.outputs}u)"):
            index = ("token", column)
            result = f"output_{slot}"
            if p.residual:
                result += " + " + k.values[-1].read(index, broadcast=k.shape)
            k.store(result, index)


def emit(k: Kernel):
    stage = k.stage
    if stage.moe is None:
        raise InvalidIR("expected an expert program")
    g, storage = stage.moe.grid, stage.moe.storage
    with k.scope(f"__kernel void {stage.symbol}(Arguments* __UNIFORM__ args)"):
        k.line("auto* arena = reinterpret_cast<uint8_t*>(args->arena);")
        k.line(f"Completion done{{{stage.ordinal}u, Fault::none, 0, 0}};")
        k.line("uint32_t worker = uint32_t(threadIdx.x);")
        for region in storage.regions:
            name = "cache" if region.name == "token" else region.name
            dtype = "uint32_t" if region.name == "experts" else "float"
            local = f"reinterpret_cast<volatile {dtype}*>(__local_mem())"
            k.line(f"auto* {name} = {local} + {region.offset//4}u;")
        k.line("#pragma clang loop unroll(disable)")
        with k.scope(f"for (uint32_t tile = blockIdx.x; tile < {g.tiles}u; tile += {stage.grid}u)"):
            k.line("++done.work;")
            k.let("item", f"tile * {g.block}u + worker")
            k.let("token", f"tile / {g.splits}u")
            k.let("first", f"(tile % {g.splits}u) * {g.output_tile}u")
            _setup(k)
            _combine(k)
        k.line("record(args, thread(), done);")
