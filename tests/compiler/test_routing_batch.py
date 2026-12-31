# SPDX-License-Identifier: Apache-2.0
"""Prove leading-axis independence and preserve logical client rows through packing."""

from dataclasses import replace
import functools
import itertools
import json
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, adapters as a, routing as r
from test_adapters import dense, random_bank
from test_routing import TOL
from test_routing_simx import examples


def make(capacity=10, *, dtype="fp32", column=False, shared=False, post=None, transpose_a=False):
    b = Builder("packer")
    x = b.input("x", (capacity, 3), dtype, "column" if column else "row")
    n = capacity if transpose_a else 3
    w = b.constant("weight", Tensor.from_array(np.eye(n, 3), dtype=dtype))
    extra = [b.input("bias", (3,))] if shared else []
    y = b.op("matmul", x, w, *extra, transpose_a=transpose_a, name="y")
    result = (y, x) if post is None else post(b, y, x)
    recipe = a.Recipe([a.Target(w, 1)])
    bank = random_bank(a.Plan(b.finish(*result), recipe))
    return r.Model.build({"alt": bank})


def client(batcher, n, key):
    t = batcher.arguments["x"]
    xs = np.arange(n*3).reshape(n, 3)/4.
    spec = replace(t, shape=xs.shape)
    return batcher.item(key, {"x": Tensor.from_array(xs, spec)},
                        {"y": ["base" if i%2 else "alt" for i in range(n)]})


class Proof(unittest.TestCase):
    def test_global_and_loss_are_unsafe(self):
        model, _, _, _ = examples()
        with self.assertRaisesRegex(InvalidIR, "controls"):
            r.Batcher(r.Plan(model.banks, policy=r.Policy("global")))
        bank, _ = dense()
        with self.assertRaisesRegex(InvalidIR, "output loses"):
            r.prove(r.Plan({"main": bank}), shared=["b"])

    def test_shared_contract(self):
        model = make(shared=True)
        plan = model.plan
        for names in (["x", "bias"], ["x"], [], ["bad"], ["bias", "bias"], {"bias"}):
            with self.subTest(names=names), self.assertRaises(InvalidIR):
                r.Batcher(plan, shared=names)
        c = r.Batcher(plan, shared=["bias"])
        self.assertEqual(c.proof.shared, ("bias",))
        self.assertEqual(c.proof.batched, ("x",))
        self.assertEqual(c.proof.routed, ("y",))
        self.assertEqual(c.proof.describe()["varying"], ("x", "y"))
        item = client(c, 2, "a")
        bias = {"bias": Tensor.splat(plan.arguments["bias"], .125)}
        with self.assertRaises(InvalidIR):
            c.pack(model, [item])
        ready = c.pack(model, [item], shared=bias)
        self.assertIs(ready.request.arguments["bias"], bias["bias"])
        s = c.schedule([item])
        response = s.verify(model, shared=bias, tolerance=TOL)
        self.assertEqual(list(response.outputs), ["a"])
        self.assertEqual(response.outputs["a"]["x"], item.arguments["x"])

    def test_position_sensitive_ops(self):
        def fixed(b, y, x):
            return (b.op("add", y, b.constant("positional", Tensor.from_array(np.eye(3), dtype="fp32"))),)
        operations = (
            fixed,
            lambda b, y, x: (b.op("cumsum", y, axis=-2),),
            lambda b, y, x: (b.op("reverse", y, axes=[0]),),
            lambda b, y, x: (b.op("transpose", y),),
            lambda b, y, x: (b.op("softmax", y, axis=0),),
            lambda b, y, x: (b.op("stack", y, y, y, axis=0),),
            lambda b, y, x: (b.op("sum", y, axes=[0]),),
            lambda b, y, x: (b.op("layer_norm", y, axis=0),),
            lambda b, y, x: (b.op("matmul", y, x),),
            lambda b, y, x: (b.op("gather", y, b.op("argmax", x, axis=1), axis=0),),
            lambda b, y, x: (b.op("take_along_axis", y, b.op("cast", x, dtype="i32"), axis=0),),
            lambda b, y, x: (b.op("topk_indices", y, axis=0, k=3),),
        )
        for op in operations:
            model = make(3, post=op)
            with self.subTest(op=op), self.assertRaises(InvalidIR):
                r.prove(model.plan)
        with self.assertRaisesRegex(InvalidIR, "consumes"):
            r.prove(make(3, transpose_a=True).plan)

    def test_safe_chain(self):
        def post(b, y, x):
            z = b.op("reshape", y, shape=(3, 1, 1, 3))
            mask = b.op("fill", shape=(1, 1), dtype="bool", value=True)
            value = b.op("attention", z, z, z, mask, causal=True)
            z = b.op("squeeze", value, axes=[2])
            z = b.op("pad", z, before=[0, 0, 1], after=[0, 0, 1])
            z = b.op("slice", z, starts=[0, 0, 1], ends=[3, 1, 4])
            z = b.op("repeat", z, axis=1, count=2)
            z = b.op("transpose", z, axes=(0, 2, 1))
            z = b.op("concat", z, z, axis=2)
            z = b.op("layer_norm", z, axis=1)
            scale = b.op("fill", dtype="fp32", shape=(), value=.125)
            quantized = b.op("quantize", z, scale)
            return y, b.op("dequantize", quantized, scale), b.op("argmax", z, axis=-1)
        m = make(3, post=post)
        c = r.Batcher(m.plan)
        items = [client(c, 2, "a"), client(c, 1, "b")]
        a1 = c.schedule(items).verify(m, tolerance=TOL)
        a2 = c.schedule(items[::-1]).verify(m, tolerance=TOL)
        self.assertEqual(a1.outputs, a2.outputs)


class Packing(unittest.TestCase):
    def test_logical_axis_and_duplicate_padding(self):
        for dtype, column in itertools.product(("fp32", "bf16"), (True, False)):
            m = make(6, dtype=dtype, column=column)
            c = r.Batcher(m.plan)
            items = [client(c, 1, "a"), client(c, 2, "b")]
            batch = c.pack(m, items)
            self.assertEqual(batch.ranges, {"a": (0, 1), "b": (1, 3)})
            self.assertEqual(batch.padding, 3)
            source = batch.request.arguments["x"].array()
            expected = np.concatenate([item.arguments["x"].array() for item in items], axis=0)
            np.testing.assert_array_equal(source[:3], expected)
            for row in source[3:]:
                np.testing.assert_array_equal(row, expected[-1])
            self.assertEqual(dict(batch.request.counts["y"]), {"alt": 2, "base": 4})
            result = r.check(batch.request, tolerance=TOL)
            delivered = batch.deliver(result)
            for item in items:
                self.assertEqual(delivered[item.key]["x"], item.arguments["x"])
            self.assertEqual(batch.describe()["padding"], 3)
            with self.assertRaises(InvalidIR):
                batch.split({"y": result.outputs["y"]})
            with self.assertRaises(InvalidIR):
                batch.deliver(r.check(c.pack(m, items[::-1]).request, tolerance=TOL))

    def test_bf16_special_payloads(self):
        m = make(4, dtype="bf16", column=True)
        c = r.Batcher(m.plan)
        raw = np.array([[0x7f81, 0, 0x8000], [0xff8c, 0xff80, 0x7f80]], dtype="<u2")
        spec = replace(c.arguments["x"], shape=(2, 3))
        value = Tensor(spec, raw.T.tobytes())
        item = c.item("first", {"x": value}, "base")
        batch = c.pack(m, [item])
        packed = batch.request.arguments["x"]
        y = Tensor.splat(m.plan.graph.types["y"], 0.)
        self.assertEqual(batch.split({"x": packed, "y": y})["first"]["x"].data, value.data)

    def test_bad_clients(self):
        m = make(3)
        c = r.Batcher(m.plan)
        a = client(c, 2, "a")
        b = client(c, 2, "b")
        for inputs in ((), (a, a), (client(r.Batcher(m.plan), 1, "bad"),), (a, None)):
            with self.assertRaises(InvalidIR):
                c.schedule(inputs)
        with self.assertRaises(InvalidIR):
            c.pack(m, [a, b])
        with self.assertRaises(InvalidIR):
            c.pack(make(3), [a])
        with self.assertRaises(InvalidIR):
            client(c, 4, "a")
        for inputs, labels in (({}, "alt"), (a.arguments, "missing"), (a.arguments, {}),
                               ({"x": None}, "alt"), (a.arguments, {"y": ["base"]})):
            with self.assertRaises(InvalidIR):
                c.item("a", inputs, labels)
        with self.assertRaises(InvalidIR):
            c.schedule([a], strategy="unknown")


def minimum(widths, capacity):
    """Independent exhaustive bin search with identical bins collapsed."""
    @functools.cache
    def search(index, space):
        if index == len(widths):
            return len(space)
        need = widths[index]
        best = search(index+1, (*space, capacity-need))
        for i, free in enumerate(space):
            if free >= need and free not in space[:i]:
                left = (*space[:i], free-need, *space[i+1:])
                best = min(best, search(index+1, tuple(sorted(left))))
        return best
    return search(0, ())


class Scheduling(unittest.TestCase):
    def test_exact_gap(self):
        m = make(10)
        c = r.Batcher(m.plan)
        items = [client(c, n, f"x{i}") for i, n in enumerate((6, 5, 3, 2, 2, 2))]
        greedy = c.schedule(items, strategy="compact")
        self.assertEqual(len(greedy.packs), 3)
        self.assertFalse(greedy.proven_optimal)
        with self.assertRaisesRegex(InvalidIR, "states"):
            c.schedule(items, strategy="exact", max_states=63)
        exact = c.schedule(items, strategy="exact", max_states=64)
        self.assertEqual(len(exact.packs), 2)
        self.assertEqual(exact.states, 64)
        self.assertEqual(exact.padding, 0)
        self.assertTrue(exact.proven_optimal)
        self.assertEqual(exact, c.schedule(items, strategy="exact"))
        completed = exact.verify(m, tolerance=TOL)
        self.assertEqual(tuple(completed.outputs), tuple(i.key for i in items))
        self.assertEqual(completed.outputs, greedy.verify(m, tolerance=TOL).outputs)
        self.assertEqual(json.loads(json.dumps(completed.describe()))["schedule"]["calls"], 2)

    def test_against_exhaustive(self):
        c = r.Batcher(make(10).plan)
        rng = np.random.default_rng(222)
        for _ in range(70):
            widths = rng.integers(1, 11, size=8).tolist()
            items = [client(c, n, f"c{i}") for i, n in enumerate(widths)]
            exact = c.schedule(items, strategy="exact")
            self.assertEqual(len(exact.packs), minimum(widths, 10))
            for strategy in ("ordered", "compact"):
                result = c.schedule(items, strategy=strategy)
                self.assertGreaterEqual(len(result.packs), len(exact.packs))
                self.assertLessEqual(result.lower_bound, len(exact.packs))
                self.assertGreaterEqual(result.padding, 0)
                self.assertTrue(all(sum(i.rows for i in pack) <= 10 for pack in result.packs))
                keys = [item.key for group in result.packs for item in group]
                self.assertEqual(sorted(keys), sorted(i.key for i in items))
                if strategy == "ordered":
                    self.assertEqual(keys, [i.key for i in items])

    def test_schedule_limits(self):
        m = make(4)
        c = r.Batcher(m.plan)
        items = [client(c, 4, key) for key in ("x", "y", "z")]
        schedule = c.schedule(items, strategy="exact", max_states=1)
        self.assertEqual(schedule.states, 0)
        for limit in r.RunBudget.__slots__:
            with self.subTest(limit=limit), self.assertRaises(InvalidIR):
                schedule.verify(m, tolerance=TOL, limits=r.RunBudget(**{limit: 1}))
        with self.assertRaises(InvalidIR):
            schedule.run(m, None, None, "no-run-here")
