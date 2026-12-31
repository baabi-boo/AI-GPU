# SPDX-License-Identifier: Apache-2.0
"""Lower cumulative and segmented sums to converged eight-lane prefix networks."""

from __future__ import annotations

from ..ir import InvalidIR
from ..scan import DISTANCES
from .emit import Kernel, coordinates


def _shuffle(k: Kernel, name: str, field: int, ceiling: int):
    """Use the exact vx_shfl_up / vx_shfl_idx encoding for every transport word."""
    with k.scope(f"const auto {name} = [](uint32_t word, uint32_t selector) -> uint32_t"):
        k.line("size_t result;")
        k.let("control", f"size_t((56u << 12u) | ({ceiling}u << 6u) | selector)")
        k.line(f'__asm__ volatile(".insn r %1, {field}, 1, %0, %2, %3" : "=r"(result) : '
               '"i"(RISCV_CUSTOM0), "r"(size_t(word)), "r"(control) : "memory");')
        k.line("return uint32_t(result);")
    k.line(";")


def _peer(k: Kernel, name: str, value: str, shift: str):
    if k.stage.scan.words == 2:
        k.let("bits", f"__builtin_bit_cast(uint64_t, {value})")
        k.let("lo", f"{name}(uint32_t(bits), {shift})")
        k.let("hi", f"{name}(uint32_t(bits >> 32u), {shift})")
        word = "uint64_t(lo) | (uint64_t(hi) << 32u)"
    else:
        word = f"{name}(__builtin_bit_cast(uint32_t, {value}), {shift})"
    k.let("peer", f"__builtin_bit_cast(Value, {word})")


def _join(k: Kernel, value: str, *, reset=False):
    # Keep one definition after a divergent packet test and require
    # it on every lane before consuming any neighbouring register.
    kind = "r" if k.dtype.integral else "f"
    fields = [f'"+{kind}"({value})', '"+r"(lane)', '"+r"(live)']
    if reset:
        fields.append('"+r"(reset)')
    k.line('__asm__ volatile("" : ' + ", ".join(fields) + ' : : "memory");')


def _index(k: Kernel, j: int):
    p = k.stage.scan.problem
    step = f"(start + {j}u)"
    position = f"({p.width-1}u - {step})" if p.reverse else step
    free = coordinates(p.batch, "row")
    return (*free[:p.axis], position, *free[p.axis:])


def _read(k: Kernel):
    p = k.stage.scan.problem
    k.line("Value total = 0;")
    if p.segmented:
        k.line("uint32_t reset = 0;")
    for j in range(k.stage.scan.grid.chunk):
        index = _index(k, j)
        k.let(f"valid{j}", f"live && start + {j}u < {p.width}u")
        k.line(f"Value x{j} = 0;")
        if p.segmented:
            k.line(f"uint32_t head{j} = 0;")
        with k.scope(f"if (valid{j})"):
            k.line(f"x{j} = Value({k.values[0].read(index)});")
            if p.segmented:
                head = k.values[1].read(index, broadcast=p.source.shape)
                k.line(f"head{j} = {head};")
        if p.segmented:
            k.line(f"if (head{j}) total = 0;")
            k.line(f"reset |= head{j};")
        k.line(f"total += x{j};")
    _join(k, "total", reset=p.segmented)


def _network(k: Kernel):
    p = k.stage.scan.problem
    for distance in DISTANCES:
        with k.scope(""):
            _peer(k, "up", "total", f"{distance}u")
            if p.segmented:
                k.let("cut", f"up(reset, {distance}u)")
            with k.scope(f"if (lane >= {distance}u)"):
                if p.segmented:
                    k.line("if (!reset) total = peer + total;")
                    k.line("reset |= cut;")
                else:
                    k.line("total = peer + total;")
        _join(k, "total", reset=p.segmented)
    # Exclusive predecessor summary, shifted out of the inclusive network.
    k.line("Value running = carry;")
    with k.scope(""):
        _peer(k, "up", "total", "1u")
        if p.segmented:
            k.let("cut", "up(reset, 1u)")
            k.line("if (lane) running = cut ? peer : carry + peer;")
        else:
            k.line("if (lane) running = carry + peer;")
    _join(k, "running")


def _publish(k: Kernel):
    p, grid = k.stage.scan.problem, k.stage.scan.grid
    expression = "float(running)" if k.stage.scan.precision == "fp64" else "running"
    for j in range(grid.chunk):
        if p.segmented:
            k.line(f"if (head{j}) running = 0;")
        if not p.exclusive:
            k.line(f"running += x{j};")
        with k.scope(f"if (valid{j})"):
            k.store(expression, _index(k, j))
        if p.exclusive:
            k.line(f"running += x{j};")
    _join(k, "running")
    # The actual completed value of the producer is the next carry.
    # A separately recomputed tree reduction would round differently.
    k.let("remaining", f"{p.width}u - wave * {grid.stride}u")
    k.let("last", f"remaining >= {grid.stride}u ? 7u : (remaining - 1u) / {grid.chunk}u")
    with k.scope(""):
        _peer(k, "gather", "running", "last")
        k.line("carry = peer;")
    _join(k, "carry")


def emit(k: Kernel):
    if k.stage.scan is None:
        raise InvalidIR("expected a cooperative prefix schedule")
    prog = k.stage.scan
    p, grid = prog.problem, prog.grid
    scalar = {"fp32": "float", "fp64": "double", "i64": "int64_t"}[prog.precision]
    k.line("#if VX_CFG_NUM_THREADS != 8")
    k.line('#error "Prefix network requires eight lanes"')
    k.line("#endif")
    with k.entry():
        k.line(f"using Value = {scalar};")
        _shuffle(k, "up", 4, 0)
        _shuffle(k, "gather", 7, 7)
        k.let("row", "item / 8u")
        k.line("uint32_t lane = item % 8u;")
        k.line(f"uint32_t live = row < {p.rows}u;")
        k.line("Value carry = 0;")
        if p.seeded:
            with k.scope("if (live)"):
                seed = k.values[2].read(coordinates(p.batch, "row"), broadcast=p.batch)
                k.line(f"carry = Value({seed});")
        k.line("#pragma clang loop unroll(disable)")
        with k.loop("wave", grid.waves):
            k.let("start", f"wave * {grid.stride}u + lane * {grid.chunk}u")
            _read(k)
            _network(k)
            _publish(k)
