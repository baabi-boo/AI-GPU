# SPDX-License-Identifier: Apache-2.0
"""Optimizer equivalence, liveness and arena safety."""

from dataclasses import replace
import itertools
import random
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, TensorType, dumps, loads
from aigpu_cc.ir import Graph
from aigpu_cc.passes import (
    CapacityError, Optimization, StoragePolicy, canonicalize, common_subexpressions, depth_first,
    eliminate_dead, fold_constants, fold_transposes, fuse_epilogues, greedy, lifetimes,
    optimize, plan_memory, pressure, schedule,
)
from aigpu_cc.program import Options, compile_graph
from aigpu_cc.reference import evaluate


def data(graph: Graph, seed=3107):
    rng = np.random.default_rng(seed)
    arguments = {}
    for arg in graph.inputs:
        if arg.type.dtype.floating:
            values = rng.normal(size=arg.type.shape).astype("f4")
        else:
            values = rng.integers(-2, 3, size=arg.type.shape)
        arguments[arg.name] = Tensor.from_array(values, arg.type)
    return arguments


class RewriteTest(unittest.TestCase):
    def same(self, graph, transformed):
        self.assertEqual(graph.inputs, transformed.inputs)
        self.assertEqual(graph.outputs, transformed.outputs)
        self.assertEqual(loads(dumps(transformed)), transformed)
        for seed in range(3):
            arguments = data(graph, seed)
            self.assertEqual(evaluate(graph, arguments), evaluate(transformed, arguments))
            plan = compile_graph(graph, target="reference")
            self.assertEqual(dict(plan.run(arguments).outputs), evaluate(graph, arguments))

    def test_dead_and_constant_budget(self):
        b = Builder()
        x = b.input("x", (4,), "i32")
        zeros = b.op("fill", shape=(4,), dtype="i32", value=0)
        q = b.op("arange", start=2, stop=6)
        b.op("floor_div", q, zeros)
        y = b.op("square", q)
        out = b.op("add", x, y)
        graph = b.finish(out)
        pruned = eliminate_dead(graph)
        self.assertEqual(len(pruned.nodes), 3)
        little = fold_constants(graph, max_bytes=16, max_work=32)
        self.assertEqual([c.name for c in little.constants], [q])
        less = fold_constants(graph, max_bytes=64, max_work=4)
        self.assertEqual(less, little)
        optimized = optimize(graph)
        self.assertEqual(optimized.folded, (y,))
        self.assertEqual(len(optimized.graph.nodes), 1)
        self.same(graph, optimized.graph)
        with self.assertRaisesRegex(InvalidIR, "division by zero"):
            optimize(b.finish(b.op("mod", q, zeros)))

    def test_multiple_uses_and_output_names(self):
        b = Builder()
        x = b.input("x", (4,), "fp32")
        p = b.op("sin", x)
        q = b.op("sin", x)
        y = b.op("sub", p, q)
        graph = b.finish(q, y)
        cse = common_subexpressions(graph)
        self.assertEqual(cse.nodes[1].kind, "copy")
        self.assertEqual(cse.nodes[2].inputs, (p, p))
        self.same(graph, cse)
        pos = b.op("fill", shape=(1,), dtype="fp32", value=0.0)
        neg = b.op("fill", shape=(1,), dtype="fp32", value=-0.0)
        signs = common_subexpressions(b.finish(pos, neg))
        self.assertEqual([n.kind for n in signs.nodes], ["fill", "fill"])
        values = evaluate(signs, data(signs))
        self.assertNotEqual(values[pos].data, values[neg].data)

    def test_logical_shape_simplification(self):
        for layout in ("row", "column"):
            b = Builder()
            x = b.input("x", (2, 3, 4), "i32", layout)
            a = b.op("transpose", x, axes=(1, 2, 0))
            a = b.op("transpose", a, axes=(2, 0, 1))
            a = b.op("unsqueeze", a, axis=0)
            a = b.op("squeeze", a, axes=(0,))
            a = b.op("reverse", a, axes=(1, 2))
            a = b.op("reverse", a, axes=(1, 0))
            a = b.op("reverse", a, axes=(0, 2))
            a = b.op("reshape", a, shape=(1, -1))
            a = b.op("broadcast", a, shape=(2, 1, 24))
            a = b.op("broadcast", a, shape=(2, 3, 24))
            a = b.op("relayout", a, layout="column")
            a = b.op("relayout", a, layout="row")
            graph = b.finish(a)
            folded = canonicalize(graph)
            self.assertLess(len(folded.nodes), 6)
            self.same(graph, folded)

    def test_compose_random_slices(self):
        rng = random.Random(1256)
        for _ in range(70):
            b = Builder()
            value = b.input("x", (2, 17, 12), "i8")
            for _ in range(3):
                dims = b.type(value).shape
                starts = tuple(rng.randrange(d) for d in dims)
                ends = tuple(rng.randint(a+1, d) for a, d in zip(starts, dims))
                steps = tuple(rng.randint(1, 8) for _ in dims)
                value = b.op("slice", value, starts=starts, ends=ends, steps=steps)
            source = b.finish(value)
            short = canonicalize(source)
            self.assertLessEqual(len(short.nodes), 2)
            operands = data(source)
            self.assertEqual(evaluate(source, operands), evaluate(short, operands))

    def test_concat(self):
        b = Builder()
        x = b.input("x", (2, 3), "i8")
        y = b.input("y", (2, 2), "i8")
        first = b.op("concat", x, y, axis=1)
        out = b.op("concat", y, first, x, axis=1)
        graph = b.finish(out)
        result = canonicalize(graph)
        self.assertEqual(result.nodes[0].inputs, (y, x, y, x))
        self.same(graph, result)

    def test_shared_concat_fanout(self):
        b = Builder()
        x = b.input("x", (1,), "i8")
        first = b.op("concat", *([x] * 1023), axis=0)
        outputs = [b.op("concat", first, x, axis=0) for _ in range(1024)]
        graph = b.finish(*outputs)
        self.assertEqual(canonicalize(graph), graph)
        program = compile_graph(graph, target="reference")
        result = program.run({"x": Tensor.splat(b.type(x), -11)})
        self.assertEqual(tuple(result.outputs), tuple(outputs))
        expected = Tensor.splat(b.type(outputs[0]), -11)
        self.assertEqual(set(result.outputs.values()), {expected})

    def test_aggregate_use_limit(self):
        b = Builder()
        x = b.input("x", (1,), "i32")
        outputs = []
        for _ in range(3):
            inner = b.op("concat", x, x, x, axis=0)
            outputs.append(b.op("concat", inner, x, axis=0))
        graph = b.finish(*outputs)
        # 15 original uses, room for just one expansion in the unsliced graph.
        with patch("aigpu_cc.passes.rewrite.MAX_USES", 17), patch("aigpu_cc.ir.graph.MAX_USES", 17):
            short = canonicalize(graph)
        self.assertEqual([len(short.values[v].inputs) for v in outputs], [4, 2, 2])
        self.same(graph, short)

    def test_matmul_transposition_and_epilogue(self):
        b = Builder()
        a = b.input("a", (2, 5, 3), "i8")
        w = b.input("w", (4, 5), "i8")
        bias = b.input("bias", (4,), "i32")
        x = b.op("transpose", a, axes=(0, 2, 1))
        y = b.op("transpose", w)
        z = b.op("matmul", x, y)
        u = b.op("add", bias, z)
        out = b.op("relu", u)
        graph = b.finish(out)
        optimized = fuse_epilogues(fold_transposes(graph))
        self.assertEqual(len(optimized.nodes), 1)
        node = optimized.nodes[0]
        self.assertEqual(node.inputs, (a, w, bias))
        self.assertEqual(node.options, {"transpose_a": True, "transpose_b": True, "activation": "relu"})
        self.same(graph, optimized)
        returned = fuse_epilogues(b.finish(z, out))
        self.assertEqual([n.kind for n in returned.nodes][-3:], ["matmul", "add", "relu"])
        shared = fuse_epilogues(b.finish(out, b.op("neg", u)))
        self.assertEqual(sum(n.kind == "matmul" for n in shared.nodes), 1)
        self.assertEqual(shared.nodes[-2].kind, "relu")
        self.same(b.finish(out, shared.outputs[-1]), shared)

    def test_float_rounding_boundary(self):
        b = Builder()
        x = b.input("x", (2, 4), "fp16")
        w = b.input("w", (3, 4), "fp16")
        bias = b.input("bias", (3,), "fp32")
        transposed = b.op("transpose", w)
        y = b.op("matmul", x, transposed)
        z = b.op("add", y, bias)
        output = b.op("gelu", z)
        g = b.finish(output)
        optimized = optimize(g).graph
        self.assertEqual([n.kind for n in optimized.nodes], ["transpose", "matmul"])
        self.same(g, optimized)
        rounded = b.op("cast", z, dtype="fp16")
        output = b.op("gelu", rounded)
        g = b.finish(output)
        self.assertEqual([n.kind for n in optimize(g).graph.nodes], ["transpose", "matmul", "cast", "gelu"])
        self.same(g, optimize(g).graph)

    def test_constant_products_stay_live(self):
        b = Builder()
        x = b.constant("x", Tensor.splat(TensorType((4, 4), "i8"), 3))
        t = b.op("matmul", x, x)
        self.assertEqual(optimize(b.finish(t)).graph.nodes[0].kind, "matmul")
        with self.assertRaises(InvalidIR):
            Optimization(fold_constants=1)
        with self.assertRaises(InvalidIR):
            Optimization(rounds=0)


class MemoryTest(unittest.TestCase):
    def test_lifetime_and_view_reuse(self):
        b = Builder()
        x = b.input("x", (8, 16), "i32")
        q = b.input("q", (16,), "i32")
        contiguous = b.op("slice", x, starts=(2, 0), ends=(6, 16))
        transposed = b.op("transpose", contiguous)
        unaligned = b.op("slice", q, starts=(1,), ends=(16,))
        end = b.op("reshape", contiguous, shape=(-1,))
        graph = b.finish(end, transposed, unaligned)
        memory = plan_memory(graph)
        self.assertEqual(memory.view_count, 2)
        self.assertEqual(memory.storage[end].offset, memory.storage[x].offset+128)
        self.assertEqual(memory.storage[x].lifetime.end, 5)
        self.assertEqual(memory.storage[unaligned].lifetime.root, unaligned)
        self.assertEqual(memory.live_peak, max(p.aligned for p in pressure(graph)))
        self.assertEqual(lifetimes(graph), tuple(s.lifetime for s in memory.slots))
        self.assertEqual(memory.fragmentation, memory.nbytes-memory.live_peak)
        self.assertFalse(plan_memory(graph, StoragePolicy(alias_views=False)).view_count)
        graph_opts = Options("reference", optimization=Optimization(canonicalize=False))
        result = compile_graph(graph, options=graph_opts).run(data(graph))
        self.assertEqual(result.outputs, evaluate(graph, data(graph)))
        self.assertEqual(sum(t.placement == "view" for t in result.traces), 2)

    def test_column_view(self):
        b = Builder()
        x = b.input("x", (2, 3, 4), "bf16", "column")
        y = b.op("transpose", x, axes=(0, 2, 1))
        z = b.op("reshape", y, shape=(-1,))
        g = b.finish(z)
        memory = plan_memory(g)
        self.assertEqual(memory.view_count, 2)
        inputs = data(g)
        self.assertEqual(memory.unpack(memory.pack(inputs)), evaluate(g, inputs))
        with self.assertRaises(CapacityError):
            memory.pack(inputs, max_bytes=1)

    def test_interval_checker_rejects_conflicts(self):
        b = Builder()
        x = b.input("x", (3, 4), "fp32")
        y = b.op("silu", x)
        z = b.op("reshape", y, shape=(12,))
        w = b.op("add", y, y)
        g = b.finish(z, w)
        memory = plan_memory(g)
        for index, offset in ((0, 64), (0, 2), (2, 0), (3, 192)):
            slots = list(memory.slots)
            slots[index] = replace(slots[index], offset=offset)
            with self.subTest(index=index), self.assertRaises(InvalidIR):
                replace(memory, slots=tuple(slots))
        with self.assertRaises(InvalidIR):
            replace(memory, nbytes=memory.nbytes+64)
        with self.assertRaises(InvalidIR):
            replace(memory, slots=memory.slots[:-1])
        with self.assertRaises(InvalidIR):
            StoragePolicy(alignment=7)
        with self.assertRaises(InvalidIR):
            StoragePolicy(alias_views=1)

    def test_schedule_choice_and_budgets(self):
        b = Builder()
        x = b.input("x", (7,), "fp32")
        y = b.input("y", (7,), "fp32")
        a = b.op("broadcast", x, shape=(256, 7))
        c = b.op("broadcast", y, shape=(256, 7))
        u = b.op("sum", a, axes=(0,))
        v = b.op("sum", c, axes=(0,))
        g = b.finish(u, v)
        original = plan_memory(g)
        best = schedule(g)
        self.assertLess(best.plan.nbytes, original.nbytes)
        self.assertEqual(best.strategy, "depth_first")
        budget = StoragePolicy(max_bytes=best.plan.nbytes)
        bounded = schedule(g, budget)
        self.assertIsNotNone(bounded.trials[0].failure)
        self.assertEqual(bounded.plan.nbytes, budget.max_bytes)
        with self.assertRaises(CapacityError):
            schedule(g, StoragePolicy(max_bytes=64))
        with self.assertRaises(InvalidIR):
            schedule(g, strategies=("unhandled",))
        with self.assertRaises(InvalidIR):
            schedule(g, strategies=())
        for candidate in (greedy(g, budget), depth_first(g)):
            self.assertEqual(evaluate(candidate, data(g)), evaluate(g, data(g)))

    def test_random_programs(self):
        rng = random.Random(4011)
        for i in range(24):
            b = Builder()
            x = b.input("x", (8, 16), "fp32")
            names = [x]
            for _ in range(25):
                op = rng.choice(("add", "neg", "sin", "cos", "relu", "copy", "minimum"))
                operands = [rng.choice(names) for _ in range(2 if op in ("add", "minimum") else 1)]
                names.append(b.op(op, *operands))
            graph = b.finish(*rng.sample(names, 8))
            expected = evaluate(graph, data(graph, i))
            options = Options("reference", storage=StoragePolicy(reuse_inputs=bool(i % 2)))
            program = compile_graph(graph, options=options)
            actual = program.run(data(graph, i))
            self.assertEqual(actual.outputs, expected)
            self.assertEqual(actual.program_sha256, program.digest())
            self.assertEqual(actual.describe()["target"], "reference")
            owners = [s for s in program.scheduled.plan.slots if s.lifetime.owns_storage]
            for a, c in itertools.combinations(owners, 2):
                if max(a.lifetime.start, c.lifetime.start) <= min(a.lifetime.end, c.lifetime.end):
                    self.assertTrue(a.end <= c.offset or c.end <= a.offset)


if __name__ == "__main__":
    unittest.main()
