# SPDX-License-Identifier: Apache-2.0
"""Lower convergent SIMT matrix regions to Vortex RV64 launch entries."""

from __future__ import annotations

from contextlib import nullcontext

from ..ir import InvalidIR
from ..rv64x.emit import Bank, Inline, guards
from ..rv64x.matrix import LANES, WORDS, Role
from ..simt.convergence import Bundle, Work
from ..simt.ir import Block, Opcode, Operation, Program
from ..simt.packing import Fetch, WordSource
from ..simt.placement import Allocation
from . import conv
from .elementwise import activation
from .emit import Kernel, constrain
from .tiled import _index, _local, origins


def _guard(checks: list[str], value: str) -> str:
    return f"({' && '.join(checks)} ? ({value}) : 0u)" if checks else value


def packed_word(k: Kernel, binding: WordSource, batch: dict[str, str], line: str, group: str,
                step: str) -> str:
    """Compose one packed K group, with zeros for every inactive scalar."""
    if k.stage.conv is not None:
        return conv.packed_word(binding, line, group, step)
    grid = binding.grid
    address = k.values[binding.source]
    access = binding.panel.access
    width = grid.kind.packing
    axis = binding.axis
    outer = f"(origin_{axis} + ({line}))"
    start = f"(({step}) * {grid.depth.tile}u + ({group}) * {width}u)"
    line_bounds = []
    split = grid.rows if binding.role is Role.A else grid.columns
    if split.waste:
        line_bounds.append(f"{outer} < {split.extent}u")

    def index(offset):
        return _index(access, {**batch, axis: outer, "k": offset})

    if binding.fetch is Fetch.WORD:
        if address.offset % 4:
            raise InvalidIR("WMMA word read needs an aligned operand base")
        checks = list(line_bounds)
        if grid.depth.waste:
            checks.append(f"{start} < {grid.depth.extent}u")
        offset = address.element(index(start))
        value = f"read<uint32_t>({address.pointer}, ({offset}) / {width}u)"
        return _guard(checks, value)

    result = []
    for slot in range(width):
        offset = f"({start} + {slot}u)" if slot else start
        value = address.read(index(offset), raw=True)
        checks = []
        if grid.depth.waste:
            checks.append(f"{offset} < {grid.depth.extent}u")
        code = f"uint32_t({_guard(checks, value)})"
        if slot:
            code = f"({code} << {slot * grid.kind.input.bits}u)"
        result.append(code)
    return _guard(line_bounds, " | ".join(result))


def _local_pointer(allocation: Allocation, role: Role, step: str) -> str:
    first = allocation.base(role, 0) // 4
    base = f"local + {first}u"
    if allocation.slots == 2:
        base += f" + (({step}) & 1u) * {allocation.stride // 4}u"
    return base


def _copy_panel(k: Kernel, role: Role, step: str, batch: dict[str, str]):
    allocation = k.stage.warp_program.allocation
    operand = allocation.operand(role)
    binding = operand.binding
    layout = operand.placement.layout
    with k.scope(""):
        k.line(f"auto* panel = {_local_pointer(allocation, role, step)};")
        writers = allocation.writers(role)
        first = f"worker - {writers.threads.start}u" if writers.first else "worker"
        header = (
            f"for (uint32_t load = {first}; load < {binding.words}u; "
            f"load += {writers.thread_count}u)"
        )
        with k.scope(header):
            if binding.copy_across_lines:
                k.let("line", f"load % {binding.lines}u")
                k.let("group", f"load / {binding.lines}u")
            else:
                k.let("line", f"load / {WORDS}u")
                k.let("group", f"load % {WORDS}u")
            k.let("slot", _local(layout, "line", "group"))
            packed = packed_word(k, binding, batch, "line", "group", step)
            k.line(f"panel[slot] = {packed};")


def _read_fragment(k: Kernel, op: Operation, batch: dict[str, str], step: str):
    allocation = k.stage.warp_program.allocation
    bank = Bank(op.result.role, op.result.id)
    operand = allocation.operand(bank.role)
    binding = operand.binding
    name = f"panel_{binding.source}"
    if op.code is Opcode.LOCAL:
        pointer = _local_pointer(allocation, bank.role, step)
        k.line(f"const uint32_t* {name} = {pointer};")
    for logical in range(WORDS):
        position = binding.position(0, 0, logical)
        line = f"warp_{binding.axis} + lane / 2u + {position.line}u"
        group = f"lane % 2u + {position.group}u"
        if op.code is Opcode.LOCAL:
            slot = _local(operand.placement.layout, line, group)
            packed = f"{name}[{slot}]"
        else:
            packed = packed_word(k, binding, batch, line, group, step)
        k.let(bank.name(logical), f"as_float({packed})")


def _issue_matrix(k: Kernel, op: Operation):
    a, b, c = op.operands
    invocation = Inline(
        k.stage.warp_program.instruction, Bank(Role.A, a), Bank(Role.B, b),
        Bank(Role.C, c), Bank(Role.C, op.result.id),
    )
    for line in invocation.compile():
        k.line(line)


def _guard_warps(k: Kernel, bundle: Bundle):
    """No partial-warp predicates or conditional CTA fences."""
    group = bundle.group
    participants = k.stage.warp_program.allocation.workers.participants
    if group == participants:
        return nullcontext()
    if bundle.work is Work.SYNCHRONIZE:
        raise InvalidIR("a CTA barrier cannot execute inside a warp mask")
    tests = []
    if group.first:
        tests.append(f"warp >= {group.first}u")
    if group.end < participants.end:
        tests.append(f"warp < {group.end}u")
    return k.scope(f"if ({' && '.join(tests)})")


def _multiply(k: Kernel, block: Block, bundle: Bundle, batch: dict[str, str], step: str):
    argument = Bank(Role.C, block.argument.id)
    for i in range(WORDS):
        k.line(f"const float {argument.name(i)} = acc_{i};")
    first, second, matrix = bundle.operations
    _read_fragment(k, first, batch, step)
    _read_fragment(k, second, batch, step)
    _issue_matrix(k, matrix)
    output = Bank(Role.C, block.output)
    for i in range(WORDS):
        k.line(f"acc_{i} = {output.name(i)};")


def _collective(k: Kernel, block: Block, bundles: tuple[Bundle, ...],
                batch: dict[str, str], step: str):
    for bundle in bundles:
        with _guard_warps(k, bundle):
            if bundle.work is Work.INITIALIZE:
                for i in range(WORDS):
                    k.line(f"acc_{i} = 0.0f;")
            elif bundle.work is Work.SYNCHRONIZE:
                k.line("__syncthreads();")
                if k.stage.conv:
                    k.line('__asm__ volatile("" : "+r"(worker));')
            elif bundle.work is Work.COPY:
                op, = bundle.operations
                if op.ahead:
                    limit = k.stage.warp_program.grid.depth.count
                    with k.scope(f"if ({step} + 1u < {limit}u)"):
                        _copy_panel(k, op.panel, f"{step} + 1u", batch)
                else:
                    _copy_panel(k, op.panel, step, batch)
            elif bundle.work is Work.MULTIPLY:
                _multiply(k, block, bundle, batch, step)
            else:
                raise InvalidIR(f"unhandled WMMA collective {bundle.work.value}")


def _epilogue(k: Kernel, logical: int, values: dict[str, str]):
    program = k.stage.warp_program
    block = program.end
    index = conv.destination(k, values) if k.stage.conv else _index(program.product.result, values)
    word = f"acc_{logical}"
    acc = word if k.dtype.floating else f"int64_t(int32_t(bits({word})))"
    registers = {block.argument.id: acc}
    for op in block.instructions:
        source = registers[op.operands[0]]
        if op.code is Opcode.BIAS:
            channel = (index[1],) if k.stage.conv else _index(program.product.bias, values)
            bias = k.values[2].read(channel)
            expression = f"{source} + {bias}"
            if k.dtype.integral:
                expression = constrain(expression, k.dtype)
        elif op.code in (Opcode.RELU, Opcode.SILU, Opcode.GELU):
            expression = activation(op.code.value, source, k.dtype)
        elif op.code is Opcode.STORE:
            k.store(source, index)
            continue
        else:
            raise InvalidIR(f"unhandled WMMA epilogue {op.code}")
        name = f"v{op.result.id}"
        k.let(name, expression)
        registers[op.result.id] = name


def _write(k: Kernel, batch: dict[str, str]):
    program = k.stage.warp_program
    fragment = program.end.argument.fragment
    p = program.product
    for logical in range(WORDS):
        base = fragment.piece(0, logical)
        with k.scope(""):
            k.let("m", f"origin_m + warp_m + lane / 2u + {base.row}u")
            k.let("n", f"origin_n + warp_n + lane % 2u + {base.column}u")
            variables = {**batch, "m": "m", "n": "n"}
            if program.grid.rows.waste or program.grid.columns.waste:
                with k.scope(f"if (m < {p.m}u && n < {p.n}u)"):
                    _epilogue(k, logical, variables)
            else:
                _epilogue(k, logical, variables)


def emit(k: Kernel):
    """All lanes execute the matrix instruction even on ragged outer and reduction tiles."""
    stage = k.stage
    program = stage.warp_program
    if type(program) is not Program:
        raise InvalidIR("expected a SIMT matrix program")
    grid = program.grid
    rectangle = grid.rectangle
    schedule = program.warp_schedule
    for text in guards(program.instruction):
        k.line(text)
    with k.scope(f"__kernel void {stage.symbol}(Arguments* __UNIFORM__ args)"):
        k.line("auto* arena = reinterpret_cast<uint8_t*>(args->arena);")
        if program.allocation.slots:
            k.line("auto* local = reinterpret_cast<uint32_t*>(__local_mem());")
        k.line("uint32_t worker = threadIdx.x;" if stage.conv else "const uint32_t worker = threadIdx.x;")
        k.let("lane", f"worker % {LANES}u")
        k.let("warp", f"worker / {LANES}u")
        k.let("warp_m", f"(warp / {rectangle.columns}u) * 8u")
        k.let("warp_n", f"(warp % {rectangle.columns}u) * 8u")
        k.line(f"Completion done{{{stage.ordinal}u, Fault::none, 0, 0}};")
        with k.scope(f"for (uint32_t tile = blockIdx.x; tile < {grid.tiles}u; tile += {stage.grid}u)"):
            if k.dtype.integral or stage.conv:
                k.let("item", f"tile * {stage.block}u + worker")
            k.line("++done.work;")
            batch = origins(k, grid, rectangle.height, rectangle.width)
            if stage.conv:
                conv.accessors(k, batch)
            for i in range(WORDS):
                k.line(f"float acc_{i};")
            with k.scope(""):
                _collective(k, program.begin, schedule.begin, batch, "0u")
            k.line("#pragma clang loop unroll(disable)")
            with k.loop("step", grid.depth.count):
                _collective(k, program.loop, schedule.loop, batch, "step")
            with _guard_warps(k, schedule.end[0]):
                _write(k, batch)
        k.line("record(args, thread(), done);")
