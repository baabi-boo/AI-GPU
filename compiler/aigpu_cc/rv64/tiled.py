# SPDX-License-Identifier: Apache-2.0
"""Lower checked cooperative TileIR regions to Vortex CTA loops and scalar instructions."""

from __future__ import annotations

from ..ir import InvalidIR
from ..tile.affine import Access, Affine
from ..tile.banks import Layout
from ..tile.block import Order
from ..tile.ir import Opcode
from ..tile.pipeline import Action, Command, schedule
from ..tile.shared import Placement, Side
from .elementwise import activation
from .emit import Coordinates, Kernel, calculation_type, constrain, coordinates


def _affine(expr: Affine, values: dict[str, str]) -> str:
    """Render only checked nonnegative indices over compiler-owned variable names."""
    if expr.constant < 0:
        raise InvalidIR("expected nonnegative cooperative indexing")
    terms = []
    for name, factor in expr.terms:
        if name not in values or factor < 0:
            raise InvalidIR(f"unsupported tile address term {name!r}")
        atom = values[name]
        terms.append(f"({atom})" if factor == 1 else f"({atom}) * {factor}u")
    if expr.constant or not terms:
        terms.append(f"{expr.constant}u")
    return " + ".join(terms)


def _index(access: Access, values: dict[str, str]) -> Coordinates:
    return tuple(_affine(expr, values) for expr in access.indices)


def _local(layout: Layout, row: str, column: str) -> str:
    """The result is a scalar index relative to the panel base."""
    if layout.transpose:
        linear = f"(({column}) * {layout.rows}u + ({row}))"
    else:
        linear = f"(({row}) * {layout.columns}u + ({column}))"
    if not layout.interleave:
        return linear
    count = layout.banks.count
    width = layout.scalars_per_word
    group = f"({linear} / {count}u)"
    bank = f"({linear} % {count}u)"
    if layout.xor_shift is not None:
        bank = f"({bank} ^ (({group} >> {layout.xor_shift}u) & {count - 1}u))"
    word = f"(({group} / {width}u) * {count}u + {bank})"
    return f"({word} * {width}u + ({group} % {width}u))"


def tile_origins(k: Kernel, grid, height: int, width: int):
    traversal = grid.traversal
    rows = grid.rows.count
    columns = grid.columns.count
    k.let("number", f"tile % {grid.plane}u")
    if traversal.order == Order.COLUMN:
        k.let("tm", f"number % {rows}u")
        k.let("tn", f"number / {rows}u")
    elif traversal.order == Order.GROUPED:
        # Avoid forming the possibly overflowing constant columns * group_rows.
        k.let("base", f"(number / {columns}u / {traversal.group_rows}u) * {traversal.group_rows}u")
        k.let("remaining", f"{rows}u - base")
        k.let("span", f"remaining < {traversal.group_rows}u ? remaining : {traversal.group_rows}u")
        k.let("within", f"number - base * {columns}u")
        k.let("tm", "base + within % span")
        k.let("tn", "within / span")
    else:
        k.let("tm", f"number / {columns}u")
        if traversal.order == Order.SNAKE:
            k.let("digit", f"number % {columns}u")
            k.let("tn", f"(tm & 1u) ? {columns - 1}u - digit : digit")
        else:
            k.let("tn", f"number % {columns}u")
    k.let("origin_m", f"tm * {height}u")
    k.let("origin_n", f"tn * {width}u")


def origins(k: Kernel, grid, height: int, width: int) -> dict[str, str]:
    tile_origins(k, grid, height, width)
    batch = coordinates(grid.product.batch, f"tile / {grid.plane}u")
    return dict(zip(grid.product.batch_axes, batch))


def _pointer(k: Kernel, placement: Placement, step: str) -> str:
    shared = k.stage.tile.candidate.shared
    offset = shared.offset(placement.side, 0) // 4
    if shared.slots == 1:
        return f"local + {offset}u"
    stride = shared.stride // 4
    return f"local + {offset}u + (({step}) & 1u) * {stride}u"


def _load(k: Kernel, placement: Placement, step: str, variables: dict[str, str]):
    tile = k.stage.tile
    product = tile.product
    left = placement.side == Side.LEFT
    panel = product.left if left else product.right
    address = k.values[0 if left else 1]
    copy = placement.pattern
    variable = "staged_a" if left else "staged_b"
    k.line(f"auto* {variable} = {_pointer(k, placement, step)};")
    with k.scope(f"for (uint32_t load = worker; load < {copy.elements}u; load += {copy.threads}u)"):
        minor = f"load % {copy.fast_extent}u"
        major = f"load / {copy.fast_extent}u"
        k.let("r", minor if copy.contiguous_rows else major)
        k.let("c", major if copy.contiguous_rows else minor)
        k.let("row", f"origin_{panel.row} + r")
        k.let("col", f"origin_{panel.column} + c")
        rows = product.domain[panel.row].extent
        cols = product.domain[panel.column].extent
        index = _index(panel.access, {**variables, panel.row: "row", panel.column: "col"})
        value = address.read(index)
        k.let("dest", _local(placement.layout, "r", "c"))
        # Every cooperative copy initializes the entire panel. Ragged tiles
        # must never observe residues from a previous physical CTA iteration.
        k.line(f"{variable}[dest] = (row < {rows}u && col < {cols}u) ? {value} : 0;")


def _copy(k: Kernel, step: str, variables: dict[str, str]):
    tile = k.stage.tile
    shared = tile.candidate.shared
    with k.scope(""):
        k.let("origin_k", f"({step}) * {tile.shape.depth}u")
        for side in tile.copy_order:
            _load(k, shared.left if side == Side.LEFT else shared.right, step, variables)


def _multiply(k: Kernel, step: str):
    tile = k.stage.tile
    product = tile.product
    shape = tile.shape
    shared = tile.candidate.shared
    split = tile.candidate.grid.depth
    with k.scope(""):
        k.line(f"const auto* panel_a = {_pointer(k, shared.left, step)};")
        k.line(f"const auto* panel_b = {_pointer(k, shared.right, step)};")
        if split.waste:
            k.let("remaining_k", f"{product.k}u - ({step}) * {shape.depth}u")
            k.let("stop", f"remaining_k < {shape.depth}u ? remaining_k : {shape.depth}u")
        else:
            k.let("stop", f"{shape.depth}u")
        k.line("#pragma clang loop unroll(disable)")
        with k.scope("for (uint32_t inner = 0; inner < stop; ++inner)"):
            for r in range(shape.thread_rows):
                slot = _local(shared.left.layout, f"row_{r}", "inner")
                k.let(f"x_{r}", f"panel_a[{slot}]")
            for c in range(shape.thread_columns):
                slot = _local(shared.right.layout, "inner", f"col_{c}")
                k.let(f"y_{c}", f"panel_b[{slot}]")
            for r in range(shape.thread_rows):
                for c in range(shape.thread_columns):
                    k.line(f"sum_{r}_{c} += x_{r} * y_{c};")


def _issue(k: Kernel, commands: tuple[Command, ...], step: str, variables: dict[str, str]):
    steps = k.stage.tile.candidate.grid.depth.count
    for command in commands:
        if command.action == Action.COPY:
            if command.ahead:
                with k.scope(f"if ({step} + 1u < {steps}u)"):
                    _copy(k, f"{step} + 1u", variables)
            else:
                _copy(k, step, variables)
        elif command.action == Action.FENCE:
            k.line("__syncthreads();")
        elif command.action == Action.COMPUTE:
            _multiply(k, step)
        else:
            raise InvalidIR("unsupported tile pipeline operation")


def _finish(k: Kernel, acc: str, variables: dict[str, str]):
    tile = k.stage.tile
    product = tile.product
    index = _index(product.result, variables)
    values = {tile.end.arguments[0].id: acc}
    for inst in tile.end.instructions:
        code = inst.code
        if code == Opcode.READ_BIAS:
            expression = k.values[2].read(_index(product.bias, variables))
        elif code == Opcode.ADD:
            left, right = (values[i] for i in inst.operands)
            expression = f"{left} + {right}"
            if k.dtype.integral:
                expression = constrain(expression, k.dtype)
        elif code in (Opcode.RELU, Opcode.SILU, Opcode.GELU):
            expression = activation(code.value, values[inst.operands[0]], k.dtype)
        elif code == Opcode.STORE:
            k.store(values[inst.operands[0]], index)
            continue
        else:
            raise InvalidIR(f"unsupported tile epilogue instruction {code}")
        value = f"out_{inst.result.id}"
        k.let(value, expression)
        values[inst.result.id] = value


def _block(k: Kernel):
    tile = k.stage.tile
    shape = tile.shape
    product = tile.product
    variables = origins(k, tile.candidate.grid, shape.rows, shape.columns)
    pipeline = schedule(tile)
    for r in range(shape.thread_rows):
        k.let(f"row_{r}", _affine(shape.row_index, {"ty": "ty", "ri": f"{r}u"}))
    for c in range(shape.thread_columns):
        k.let(f"col_{c}", _affine(shape.column_index, {"tx": "tx", "ci": f"{c}u"}))
    for r in range(shape.thread_rows):
        for c in range(shape.thread_columns):
            k.line(f"{calculation_type(k.dtype)} sum_{r}_{c} = 0;")
    _issue(k, pipeline.prologue, "0u", variables)
    k.line("#pragma clang loop unroll(disable)")
    with k.loop("step", pipeline.steps):
        _issue(k, pipeline.body, "step", variables)
    for r in range(shape.thread_rows):
        for c in range(shape.thread_columns):
            with k.scope(""):
                k.let("m", f"origin_m + row_{r}")
                k.let("n", f"origin_n + col_{c}")
                with k.scope(f"if (m < {product.m}u && n < {product.n}u)"):
                    _finish(k, f"sum_{r}_{c}", {**variables, "m": "m", "n": "n"})


def emit(k: Kernel):
    """All loops enclosing CTA fences are uniform. Only copy and store tails diverge."""
    stage = k.stage
    if stage.tile is None:
        raise InvalidIR("expected a cooperative tile program")
    shape = stage.tile.shape
    grid = stage.tile.candidate.grid
    scalar = "float" if k.dtype.floating else "int32_t"
    with k.scope(f"__kernel void {stage.symbol}(Arguments* __UNIFORM__ args)"):
        k.line("auto* arena = reinterpret_cast<uint8_t*>(args->arena);")
        k.line(f"auto* local = reinterpret_cast<{scalar}*>(__local_mem());")
        k.line("const uint32_t worker = threadIdx.x;")
        k.let("tx", f"worker % {shape.threads_x}u")
        k.let("ty", f"worker / {shape.threads_x}u")
        k.line(f"Completion done{{{stage.ordinal}u, Fault::none, 0, 0}};")
        with k.scope(f"for (uint32_t tile = blockIdx.x; tile < {grid.tiles}u; tile += {stage.grid}u)"):
            if k.dtype.integral:
                k.let("item", f"tile * {shape.threads}u + worker")
            k.line("++done.work;")
            _block(k)
        k.line("record(args, thread(), done);")
