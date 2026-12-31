# SPDX-License-Identifier: Apache-2.0
"""Grid, fragment, folding and arbitration checks for the shared matrix target."""

from dataclasses import asdict, replace
import itertools
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, TensorType
from aigpu_cc import rv64, tile
from aigpu_cc.ir import DType
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_cc.passes import CapacityError
from aigpu_cc.reference import evaluate


def suite(seed=109):
    """A heterogeneous multi-entry module, including reused and broadcast operands."""
    rng = np.random.default_rng(seed)
    graph = Builder("matrices")
    bindings = {}
    results = []

    def value(name, shape, dtype, column):
        if dtype == "i8":
            raw = rng.integers(-128, 128, size=shape)
        elif dtype == "u8":
            raw = rng.integers(0, 256, size=shape)
        elif dtype == "i32":
            raw = rng.integers(-512, 512, size=shape)
        else:
            raw = rng.normal(size=shape) * 0.25
        tensor = Tensor.from_array(raw, dtype=dtype, layout="column" if column else "row")
        bindings[name] = tensor
        return graph.input(name, tensor.type)

    def gemm(left, right, dtype, bias=None, act="none", *, ta=False, tb=False, ca=False, cb=False):
        index = len(results)
        operands = [value(f"a{index}", left, dtype, ca), value(f"b{index}", right, dtype, cb)]
        if bias is not None:
            kind = "i32" if dtype in ("i8", "u8") else "fp32"
            operands.append(value(f"bias{index}", bias, kind, len(bias) >= 2))
        result = graph.op("matmul", *operands, transpose_a=ta, transpose_b=tb,
                          activation=act, name=f"out{index}")
        results.append(result)

    gemm((11, 7), (17, 7), "i8", (17,), "relu", tb=True)
    gemm((2, 1, 3, 5), (1, 2, 5, 9), "u8", (2, 1, 3, 1), ca=True, cb=True)
    gemm((9, 5), (3, 9), "fp16", (1, 3), "gelu", ta=True, tb=True, ca=True)
    gemm((4, 1), (1, 11), "bf16", (), "silu", cb=True)
    gemm((2, 4, 1), (4, 6), "fp32", ta=True, cb=True)
    rhs = value("rhs", (3, 3), "fp32", True)
    results.append(graph.op("matmul", rhs, rhs, name="square"))
    return graph.finish(*results), bindings


def specimen(m=9, n=11, k=5):
    b = Builder()
    a = b.input("a", (m, k), "i8")
    w = b.input("w", (k, n), "i8")
    graph = b.finish(b.op("matmul", a, w, name="out"))
    return tile.Contraction.from_graph(graph, "out")


def overflow():
    b = Builder("overflow")
    a = b.input("x", (5, 2), "i8")
    w = b.input("w", (2, 3), "i8")
    bias = b.input("bias", (5, 3), "i32")
    graph = b.finish(b.op("matmul", a, w, bias, activation="relu", name="y"))
    values = np.zeros((5, 3), dtype=np.int32)
    values[4, 2] = -(1 << 31)
    bindings = {
        "x": Tensor.splat(b.type(a), 1),
        "w": Tensor.splat(b.type(w), -1),
        "bias": Tensor.from_array(values, b.type(bias)),
    }
    return graph, bindings


class AffineTests(unittest.TestCase):
    def test_integer_algebra(self):
        a = tile.Affine.variable("a")
        b = tile.Affine.variable("b")
        expr = 17 - (a * 3 - 2 * b + a + 1)
        self.assertEqual(expr.terms, (("a", -4), ("b", 2)))
        self.assertEqual(expr.constant, 16)
        self.assertEqual(expr.substitute({"a": b, "b": a}), 16 - 4 * b + 2 * a)
        self.assertEqual(expr * 0, tile.Affine())
        self.assertEqual(expr + 4 * a - 2 * b, tile.Affine.of(16))
        domain = tile.Box.of({"a": 5, "b": 7})
        values = [expr.evaluate(p) for p in domain.enumerate()]
        self.assertEqual(expr.bounds(domain), tile.Interval(min(values), max(values)))
        section = domain.clipped({"a": -2, "b": 4}, {"a": 4, "b": 5})
        self.assertEqual(section.elements, 6)
        self.assertIsNone(domain.clipped({"b": 7}, {"b": 6}))
        self.assertEqual(section.project(("a",)).axes, (("a", tile.Interval(0, 1)),))
        self.assertEqual(domain.replace("a", section["a"]).elements, 14)
        self.assertEqual(list(tile.Box.of({}).enumerate()), [{}])
        with self.assertRaisesRegex(InvalidIR, "budget"):
            list(domain.enumerate(limit=34))

    def test_indexing_and_aliases(self):
        m, n = tile.Affine.of("m"), tile.Affine.of("n")
        domain = tile.Box.of({"m": 3, "n": 5})
        spec = TensorType((3, 5), "fp16", "column")
        reverse = tile.Access(spec, (m, 4 - n))
        self.assertTrue(reverse.covers(domain))
        self.assertEqual(reverse.byte_interval(domain), tile.Interval(0, 29))
        self.assertEqual(reverse.byte_offset({"m": 1, "n": 3}), 8)
        self.assertEqual(reverse.substitute({"m": 1}).footprint(domain), 10)
        rows = tile.Access.broadcast(TensorType((1, 5), "fp32"), domain, ("m", "n"))
        self.assertFalse(rows.injective(domain))
        self.assertEqual(rows.footprint(domain), 20)
        mixed = tile.Access(TensorType((15,), "i32"), (5 * m + n,))
        self.assertTrue(mixed.covers(domain))
        with self.assertRaisesRegex(InvalidIR, "projected"):
            mixed.footprint(domain)
        with self.assertRaisesRegex(InvalidIR, "escapes"):
            reverse.substitute({"m": 3}).verify(domain)

    def test_errors(self):
        a = tile.Affine.of("a")
        for bad in ("", "M", "step+1", "  a", "a" * 32):
            with self.assertRaises(InvalidIR):
                tile.Affine.of(bad)
        for malformed in ((("b", 1), ("a", 2)), (("a", 0),), (("a", 1), ("a", 2))):
            with self.assertRaises(InvalidIR):
                tile.Affine(malformed)
        for bad in (True, 1.0, 1 << 63):
            with self.assertRaises(InvalidIR):
                a * bad
        with self.assertRaises(InvalidIR):
            a.evaluate({})
        with self.assertRaises(InvalidIR):
            (a * (1 << 62)).bounds(tile.Box.of({"a": 3}))
        with self.assertRaises(InvalidIR):
            tile.Box.of({"a": 4}).validate({"a": -1})
        with self.assertRaises(InvalidIR):
            tile.Box.of({"a": 4}).replace("a", tile.Interval(0, 4))

    def test_matrix_maps(self):
        graph, values = suite()
        for node in graph.nodes:
            product = tile.Contraction.from_graph(graph, node.name)
            self.assertEqual(product.operation, node)
            for batch in range(product.batches):
                point = product.batch_point(batch)
                self.assertEqual(product.batch_number(point), batch)
                for m in {0, product.m - 1}:
                    for n in {0, product.n - 1}:
                        for k in {0, product.k - 1}:
                            position = {**point, "m": m, "n": n, "k": k}
                            for i, panel in enumerate((product.left, product.right)):
                                value = values[node.inputs[i]].array()
                                if node.options["transpose_a" if i == 0 else "transpose_b"]:
                                    value = value.swapaxes(-1, -2)
                                expanded = np.broadcast_to(value, product.batch + value.shape[-2:])
                                indices = panel.access.coordinates(position)
                                a = values[node.inputs[i]].array()[indices]
                                b = expanded[(*point.values(), position[panel.row], position[panel.column])]
                                self.assertEqual(a, b)
            counts = product.footprint()
            self.assertEqual(counts.left, product.inputs[0].nbytes)
            self.assertEqual(counts.right, product.inputs[1].nbytes)
            self.assertEqual(counts.result, node.type.nbytes)
            self.assertEqual(counts.total, counts.reads + counts.result)
            if product.bias:
                self.assertEqual(counts.bias, product.inputs[2].nbytes)
        with self.assertRaises(InvalidIR):
            tile.Contraction.from_graph(graph, "rhs")


class BlockingTests(unittest.TestCase):
    def test_splits(self):
        for extent in range(1, 28):
            for size in range(1, 13):
                split = tile.Split(extent, size)
                lengths = tuple(split.valid(i) for i in range(split.count))
                self.assertEqual(lengths, tuple(k for k, n in split.pieces() for _ in range(n)))
                self.assertEqual(split.final, lengths[-1])
                self.assertEqual(sum(lengths), extent)
                self.assertEqual(split.waste, size - split.final)
                for point in range(extent):
                    i, inner = split.locate(point)
                    self.assertLess(inner, split.valid(i))
                    self.assertEqual(split.start(i) + inner, point)

    def test_order(self):
        for traversal in (tile.Traversal(), tile.Traversal("column"), tile.Traversal("snake"),
                          tile.Traversal("grouped", 2), tile.Traversal("grouped", 7)):
            for rows, cols in ((1, 1), (1, 5), (5, 1), (5, 7), (8, 6), (17, 3)):
                with self.subTest(traversal=traversal, rows=rows, columns=cols):
                    visits = [traversal.tile(i, rows, cols) for i in range(rows * cols)]
                    self.assertEqual(len(set(visits)), rows * cols)
                    for i, pair in enumerate(visits):
                        self.assertEqual(i, traversal.ordinal(*pair, rows, cols))
        with self.assertRaises(InvalidIR):
            tile.Traversal("row", 2)

    def test_full_layout(self):
        p = specimen(7, 19, 9)
        for shape in (tile.Shape(1, 2, 2, 1, 1), tile.Shape(3, 1, 1, 2, 8),
                      tile.Shape(2, 2, 4, 4, 6), tile.Shape(1, 1, 1, 1, 5)):
            for order in (tile.Traversal(), tile.Traversal("grouped", 2)):
                grid = tile.Grid(p, shape, order)
                grid.verify()
                blocks = min(grid.tiles, 4)
                visited = set()
                work = 0
                for block in range(blocks):
                    for output in grid.persistent(block, blocks):
                        self.assertEqual(output.ordinal % blocks, block)
                        for k in range(grid.depth.count):
                            work += grid.window(output.ordinal, k).elements
                        for i in range(output.height):
                            for j in range(output.width):
                                point = {"m": output.row + i, "n": output.column + j}
                                author, fragment = grid.owner(point)
                                self.assertEqual(author, output)
                                self.assertEqual(fragment, shape.owner(i, j))
                                visited.add((author.ordinal, fragment))
                self.assertEqual(work, p.macs)
                self.assertEqual(len(visited), p.m * p.n)
                self.assertEqual(grid.padding + len(visited), grid.padded_elements)

    def test_rejected_geometry(self):
        for args in ((1, 1, 1, 1, 0), (1, 1, 1, 9, 1), (1, 3, 8, 3, 1),
                     (2, 5, 1, 1, 1), (2, 2, 2, 2, 65)):
            with self.assertRaises(InvalidIR):
                tile.Shape(*args)
        shape = tile.Shape(1, 1, 1, 1, 2)
        with self.assertRaises(InvalidIR):
            shape.fragment(8, 0, 0)
        with self.assertRaises(InvalidIR):
            shape.owner(0, -1)
        with self.assertRaises(InvalidIR):
            tile.Grid(specimen(), shape).owner({"m": 4, "n": 0, "k": 0})


class MemoryTests(unittest.TestCase):
    def test_arbitration(self):
        banks = tile.Banks()
        offsets = (0, 64, 0, 4, 68, 8, 72, None)
        result = banks.grant(offsets, access_bytes=4)
        self.assertEqual(result.passes, ((0, 2, 3, 5), (1, 4, 6)))
        self.assertEqual(result.joined_reads, 3)
        self.assertEqual(result.replays, 1)
        for operation in (tile.Operation.STORE, tile.Operation.ATOMIC):
            stores = banks.grant(offsets, access_bytes=4, operation=operation)
            self.assertEqual(stores.passes, ((0, 5), (1, 6), (2,), (3,), (4,)))
            self.assertEqual(stores.joined_reads, 0)
        empty = banks.grant((None,) * 8, access_bytes=1)
        self.assertEqual(empty.passes, ())
        self.assertEqual(empty.replays, 0)
        self.assertEqual(banks.bank(5 * 64 + 40), 5)
        for offsets in ((3,) * 8, (0,) * 9, (-1,) * 8):
            with self.assertRaises(InvalidIR):
                banks.grant(offsets, access_bytes=4)

    def test_layout_roundtrip(self):
        for rows, cols in ((1, 9), (3, 7), (5, 12), (8, 17)):
            for size, transposed, shift in itertools.product((1, 2, 4, 8), (False, True), (None, 0, 2)):
                layout = tile.Layout(rows, cols, size, transpose=transposed, xor_shift=shift)
                layout.verify()
                inverse = [layout.position(i) for i in range(layout.bytes // size)]
                self.assertEqual(inverse.count(None) * size, layout.padding)
                self.assertEqual(len(set(inverse) - {None}), rows * cols)
                for i, position in enumerate(inverse):
                    if position is not None:
                        self.assertEqual(layout.address(*position), i * size)
        with self.assertRaises(InvalidIR):
            tile.Layout(3, 4, 4, interleave=False, xor_shift=1)
        with self.assertRaises(InvalidIR):
            tile.Layout(3, 4, 4).verify(limit=11)

    def test_predicted_requests(self):
        rng = np.random.default_rng(153)
        for banks in (tile.Banks(), tile.Banks(4, 4, 4), tile.Banks(16, 16, 16)):
            for _ in range(96):
                offsets = tuple(None if x < 0 else 4 * int(x)
                                for x in rng.integers(-8, 60, size=banks.lanes))
                for op in tile.Operation:
                    grants = banks.grant(offsets, access_bytes=4, operation=op)
                    active = tuple(x for x in offsets if x is not None)
                    self.assertEqual(len(grants.passes),
                                     banks.passes(active, reading=op is tile.Operation.LOAD))
                    self.assertEqual(sum(map(len, grants.passes)), len(active))

    def test_copies(self):
        product = specimen()
        shape = tile.Shape(2, 1, 2, 2, 5)
        shared = tile.allocate(product, shape, slots=2)
        shared.verify(product, shape)
        self.assertEqual(shared.resident_blocks, 4)
        self.assertEqual(shared.traffic.groups, shared.left.total.groups + shared.right.total.groups)
        self.assertEqual(shared.traffic.replays, 0)
        self.assertEqual(shared.offset(tile.Side.LEFT, 0), shared.offset(tile.Side.LEFT, 2))
        self.assertEqual(shared.offset(tile.Side.RIGHT, 1), shared.stride + shared.left.layout.bytes)
        self.assertEqual(shared.describe()["padding_bytes"], shared.padding)
        self.assertEqual(shared.left.pattern.rounds, 2)
        self.assertGreater(shared.left.pattern.cache_lines(product.left, (4, 5)), 0)
        explicit = tile.allocate(product, shape, slots=2, policy=tile.Policy.LINEAR)
        self.assertGreater(explicit.traffic.replays, shared.traffic.replays)
        with self.assertRaises(InvalidIR):
            tile.allocate(product, shape, slots=2, limit=shared.bytes - 1)
        with self.assertRaises(InvalidIR):
            tile.place(tile.Side.RIGHT, shape, product.left)



class SelectionTests(unittest.TestCase):
    def test_budgeted_search(self):
        x = specimen(57, 96, 129)
        base = tile.TilePolicy(slots=2, shared_limit=2048, shortlist=3)
        selected = tile.search(x, 16, base, max_blocks=4)
        self.assertGreater(len(selected.trials), 3)
        self.assertEqual(selected.admitted, 3)
        self.assertEqual(selected.selected.cost.score,
                         min(t.cost.score for t in selected.trials if t.admitted))
        for trial in selected.trials:
            if trial.admitted:
                self.assertLessEqual(trial.optimistic, trial.cost.score)
                self.assertEqual(trial.reason, "")
            else:
                self.assertTrue(trial.reason)
        self.assertEqual(len(selected.describe(detailed=True)["trials"]), len(selected.trials))
        candidate = selected.selected
        candidate.verify(base, max_blocks=4)
        with self.assertRaises(InvalidIR):
            candidate.verify(replace(base, slots=1), 4)
        with self.assertRaises(InvalidIR):
            replace(candidate, cost=replace(candidate.cost, score=1)).verify(base, 4)
        with self.assertRaises(CapacityError):
            tile.search(x, 16, base, max_work=128)
        with self.assertRaises(CapacityError):
            tile.search(x, 16, replace(base, min_resident=5))
        with self.assertRaises(CapacityError):
            tile.search(x, 16, replace(base, shared_limit=64))
        with self.assertRaises(InvalidIR):
            list(tile.shapes(x, 12, base))

    def test_stage_protocol(self):
        graph, _ = suite()
        policy = tile.TilePolicy(tile.Shape(2, 1, 1, 2, 3), tile.Traversal("grouped", 2),
                                 slots=2, layout="auto")
        options = rv64.Options(tiling=policy, max_blocks=3)
        record = decode_json(encode_json(options.describe()), limit=1 << 20)
        self.assertEqual(rv64.Options.parse(record), options)
        record["tiling"]["shape"]["depth"] = 0
        with self.assertRaises(InvalidIR):
            rv64.Options.parse(record)
        with self.assertRaises(InvalidIR):
            replace(options, block=8)
        plan = rv64.lower(graph, options)
        self.assertEqual(plan.describe()["backend"], "shared-matmul")
        module = rv64.emit_source(plan)
        self.assertEqual(module.count(b"__local_mem()"), len(plan.stages))
        self.assertEqual(module.count(b"__syncthreads()"), 2 * len(plan.stages))
        self.assertNotIn(b"None", module)
        self.assertIn(b"step + 1u", module)
        self.assertEqual(len(plan.descriptor()), 24 + 20 * len(plan.stages))
        for stage in plan.stages:
            self.assertEqual(stage.items, sum(stage.thread_work(t) for t in range(stage.threads)))
            self.assertEqual(stage.grid, min(3, stage.tile.candidate.grid.tiles))
            self.assertEqual(len(stage.tile.digest()), 64)
            self.assertIn("tile.contract", stage.tile.assembly())
            with self.assertRaises(InvalidIR):
                replace(stage, local_bytes=0)
            with self.assertRaises(InvalidIR):
                replace(stage, items=1)
        self.assertNotEqual(plan.digest(), rv64.lower(graph).digest())
        b = Builder()
        g = b.finish(b.op("relu", b.input("x", (4,), "fp32")))
        with self.assertRaisesRegex(InvalidIR, "live matrix"):
            rv64.lower(g, options)

    def test_typed_provenance(self):
        b = Builder()
        x = b.input("x", (8, 8), "fp32")
        y = b.input("y", (8, 8), "fp32")
        z = b.input("z", (8,), "fp32")
        graph = b.finish(b.op("matmul", x, y, z, activation="gelu", name="out"))
        policy = tile.TilePolicy(tile.Shape(1, 1, 8, 1, 8))
        ir = tile.lower(tile.Contraction.from_graph(graph, "out"), 8, policy)
        a, w, publish, multiply, retire = ir.reduce.instructions
        self.assertEqual(a.result.type, w.result.type)
        legal = replace(ir.reduce, instructions=(w, a, publish, multiply, retire))
        other = replace(ir, reduce=legal)
        self.assertEqual(other.copy_order, (tile.Side.RIGHT, tile.Side.LEFT))
        self.assertNotEqual(other.digest(), ir.digest())
        args = (multiply.operands[0], w.result.id, a.result.id, publish.result.id)
        swapped = replace(multiply, operands=args)
        invalid = replace(ir.reduce, instructions=(a, w, publish, swapped, retire))
        with self.assertRaisesRegex(InvalidIR, "provenance"):
            replace(ir, reduce=invalid)
        wrong = replace(a, result=replace(a.result, type=tile.Type(tile.Space.FENCE, (), None)))
        invalid = replace(ir.reduce, instructions=(wrong, w, publish, multiply, retire))
        with self.assertRaisesRegex(InvalidIR, "expected"):
            replace(ir, reduce=invalid)
        with self.assertRaisesRegex(InvalidIR, "undefined"):
            replace(ir.reduce, instructions=(a, w, multiply, publish, retire))
        with self.assertRaisesRegex(InvalidIR, "unused"):
            replace(ir.reduce, output=multiply.result.id)
        with self.assertRaisesRegex(InvalidIR, "redefinition"):
            replace(ir.reduce, instructions=(a, a, w, publish, multiply, retire))
        with self.assertRaises(InvalidIR):
            tile.Type(tile.Space.FENCE, (), DType.I32)
        with self.assertRaises(InvalidIR):
            replace(ir, end=ir.begin)

    def test_pipelines(self):
        for count in (1, 2, 3, 5, 64, 65):
            for slots in (1, 2):
                schedule = tile.make_pipeline(count, slots)
                ticks = list(schedule.trace())
                for action in (tile.Action.COPY, tile.Action.COMPUTE):
                    partition = [t for t in ticks if t.action == action]
                    self.assertEqual([t.step for t in partition], list(range(count)))
                    self.assertEqual([t.slot for t in partition], [i % slots for i in range(count)])
                fences = sum(t.action == tile.Action.FENCE for t in ticks)
                self.assertEqual(fences, 2 * count if slots == 1 else count + 1)
        long = tile.make_pipeline((1 << 31) - 1, 2)
        self.assertEqual(long.fences, 1 << 31)
        with self.assertRaisesRegex(InvalidIR, "trace limit"):
            list(long.trace())
        load = tile.Command(tile.Action.COPY)
        compute = tile.Command(tile.Action.COMPUTE)
        fence = tile.Command(tile.Action.FENCE)
        for bad in ((load, compute, fence), (load, fence, compute), (load, load, fence),
                    (load, fence, compute, fence, fence), (load, fence)):
            with self.assertRaises(InvalidIR):
                tile.Pipeline(3, 1, (), bad)
        with self.assertRaises(InvalidIR):
            tile.Command(tile.Action.FENCE, 1)
        with self.assertRaises(InvalidIR):
            tile.Pipeline(1, 2, (compute,), (fence,))


if __name__ == "__main__":
    unittest.main()
