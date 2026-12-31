# SPDX-License-Identifier: Apache-2.0
"""Check exact trilinear forms and scheduled FP32 scalar fold ordering."""

import itertools
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, Builder, InvalidIR, Tensor, TensorType, conv, reference, rv64
from aigpu_cc.rv64.reductions import ordered_fold
from test_conv import build


def scalar(inputs, dtype="fp32"):
    b = Builder()
    x, w, dy = [b.input(key, (1, 1, 1, 1), dtype) for key in ("x", "w", "dy")]
    training = conv.training(b, x, w, dy)
    tensors = {k: Tensor.splat(b.type(k), v) for k, v in zip((x, w, dy), inputs, strict=True)}
    graph = b.finish(*training.outputs())
    return graph, {**tensors, **reference.evaluate(graph, tensors)}


class Duality(unittest.TestCase):
    def test_orders(self):
        for dtype, order, columns in (("fp16", "outer", ("dy",)), ("bf16", "spatial", ("w", "x"))):
            graph, inputs = build(dtype=dtype, columns=columns, shape=(1, 4, 5, 4))
            plan = rv64.lower(graph, rv64.Options(conv=conv.Policy(order=order)))
            observed = rv64.replay_scheduled(plan, inputs)
            triple = conv.Triplet.find(graph)
            values = {**inputs, **observed.outputs}
            audit = triple.audit(values)
            self.assertTrue(audit.within())
            self.assertEqual(audit.describe()["real_products"], triple.forward.valid_products)
            self.assertEqual(audit.elements, sum(values[k].type.numel for k in triple.names))
            key = graph.outputs[1]
            tensor = values[key]
            corrupted = tensor.array().copy()
            corrupted[:, :2] = 0.
            changed = {**values, key: Tensor.from_array(corrupted, tensor.type)}
            check = triple.audit(changed)
            self.assertFalse(check.within())
            self.assertTrue(check.groups[1].within())
            self.assertFalse(check.groups[0].within())
            self.assertTrue(check.groups[0].within(rtol=1.))
            with self.assertRaises(InvalidIR):
                check.within(rtol=float("inf"))

    def test_subnormal_underflow(self):
        for kind, power in (("fp16", -24), ("bf16", -133), ("fp32", -149)):
            graph, values = scalar([2.**power, -2.**power, 2.**power], kind)
            audit = conv.Triplet.find(graph).audit(values)
            group, = audit.groups
            info = group.describe()
            self.assertEqual(info["expected"], -2.**(power*3))
            self.assertEqual(info["sum_abs"], 2.**(power*3))
            if kind == "fp16":
                self.assertTrue(audit.within())
            else:
                self.assertEqual(info["scaled_max_error"], 1.)
                self.assertFalse(group.within())
                self.assertFalse(group.within(rtol=.9999999999999999))
                self.assertTrue(group.within(atol=2.**(3*power)))
                self.assertTrue(group.within(rtol=1.))

    def test_padding_and_nonfinite(self):
        graph, inputs = build(shape=(1, 1, 1, 1), kernel=(1, 1), filters=1, groups=1,
                              stride=(4, 4), padding=(1, 1, 1, 1))
        triple = conv.Triplet.find(graph)
        values = {**inputs, **reference.evaluate(graph, inputs)}
        audit = triple.audit(values)
        self.assertTrue(audit.within())
        self.assertEqual(audit.groups[0].products, 0)
        self.assertIsNone(audit.groups[0].describe()["scaled_max_error"])
        invalid = Tensor.splat(values["x"].type, float("nan"))
        with self.assertRaisesRegex(ArithmeticFault, "nonfinite x"):
            triple.audit({**values, "x": invalid})
        with self.assertRaisesRegex(InvalidIR, "missing"):
            triple.audit(inputs)
        with self.assertRaisesRegex(InvalidIR, "result type"):
            triple.audit({**values, graph.outputs[1]: inputs["x"]})

    def test_argument_validation(self):
        graph, args = build()
        triple = conv.Triplet.find(graph)
        with self.assertRaisesRegex(InvalidIR, "budget"):
            triple.admit(conv.AuditLimits(max_elements=triple.elements-1))
        with self.assertRaisesRegex(InvalidIR, "budget"):
            triple.admit(conv.AuditLimits(max_products=triple.forward.valid_products-1))
        with self.assertRaisesRegex(InvalidIR, "budget"):
            triple.admit(conv.AuditLimits(max_groups=1))
        with self.assertRaisesRegex(InvalidIR, "conv2d_dx"):
            conv.Triplet.find(graph, dx=graph.outputs[2])
        other = conv.Triplet.find(build(shape=(2, 4, 4, 5))[0])
        with self.assertRaisesRegex(InvalidIR, "geometry"):
            conv.Triplet(triple.forward, other.data, triple.filters)
        b = Builder()
        for key, value in args.items():
            b.input(key, value.type)
        b.input("w2", args["w"].type)
        y = b.op("conv2d", "x", "w2", **triple.forward.operation.options)
        dx, dw = (b.op(node.kind, *node.inputs, **node.options)
                  for node in (triple.data.operation, triple.filters.operation))
        with self.assertRaisesRegex(InvalidIR, "share"):
            conv.Triplet.find(b.finish(y, dx, dw))


class OrderedReduction(unittest.TestCase):
    def test_strided_and_chunked(self):
        rng = np.random.default_rng(901)
        for dtype, layout, kind in itertools.product(("fp16", "bf16", "fp32"),
                                                       ("row", "column"), ("mean", "sum")):
            spec = TensorType((2, 2, 2, 5), dtype, layout)
            b = Builder()
            x = b.input("x", spec)
            node, = b.finish(b.op(kind, x, axes=(3, 2, 0), keepdims=True)).nodes
            vals = rng.integers(-8, 8, size=spec.shape)*np.exp2(rng.integers(-13, 12, spec.shape))
            source = Tensor.from_array(vals, spec)
            truth = np.zeros((1, 2, 1, 1), dtype="f4")
            for i, j, k, l in np.ndindex(spec.shape):
                truth[0, j, 0, 0] += np.float32(source.array()[i, j, k, l])
            if kind == "mean":
                truth /= np.float32(20.)
            actual = ordered_fold(node, source)
            np.testing.assert_array_equal(actual.array(), truth)

        for size, rows in ((131073, 1), (2, 32771)):
            b = Builder()
            x = b.input("x", (rows, size), "bf16")
            node, = b.finish(b.op("sum", x, axes=(-1,))).nodes
            numbers = np.ones((rows, size), dtype="f4")
            numbers[:, 0], numbers[:, -1] = 2.**40, -2.**40
            output = ordered_fold(node, Tensor.from_array(numbers, b.type(x)))
            self.assertFalse(output.array().any())
            with self.assertRaisesRegex(InvalidIR, "canonical"):
                ordered_fold(node, None)

    def test_scheduled_bias(self):
        graph, args = build(dtype="bf16", kernel=(3, 3), dilation=(1, 1), columns=("x", "w", "dy"))
        rng = np.random.default_rng(417)
        for key in ("x", "w", "dy"):
            spec = args[key].type
            values = rng.uniform(-1., 1., spec.shape)*np.exp2(rng.integers(-21, 21, spec.shape))
            args[key] = Tensor.from_array(values, spec)
        plan = rv64.lower(graph, rv64.Options(block=8, conv=conv.Policy(order="outer")))
        replay = rv64.replay_scheduled(plan, args)
        db = graph.outputs[-1]
        self.assertEqual(replay.ordered_folds, (db,))
        truth = np.zeros(4, dtype="f4")
        for batch in args["dy"].array():
            for j, channel in enumerate(batch):
                for value in channel.flat:
                    truth[j] += value
        np.testing.assert_array_equal(replay.outputs[db].array(), truth)
