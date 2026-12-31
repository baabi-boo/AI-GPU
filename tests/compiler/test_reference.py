# SPDX-License-Identifier: Apache-2.0
"""Interpreter arithmetic, shape and numerical tests."""

import math
import unittest

import numpy as np

from aigpu_cc.ir import ArithmeticFault, Builder, InvalidIR, Tensor, TensorType, dumps, loads
from aigpu_cc.reference import Limits, evaluate


def op(kind, *arrays, **attrs):
    builder = Builder()
    tensors = {}
    for i, value in enumerate(arrays):
        tensor = value if isinstance(value, Tensor) else Tensor.from_array(value)
        tensors[builder.input(f"x{i}", tensor.type)] = tensor
    result = builder.op(kind, *tensors, name="out", **attrs)
    graph = builder.finish(result)
    wire = loads(dumps(graph))
    return evaluate(wire, tensors)[result].array()


class ElementwiseTest(unittest.TestCase):
    def test_elementwise(self):
        x = np.array([0.125, 0.5, 1.75, 3.25], np.float32)
        for name, fn in {
            "abs": abs, "exp": math.exp, "expm1": math.expm1,
            "log": math.log, "log1p": math.log1p, "floor": math.floor,
            "ceil": math.ceil, "round": round, "sqrt": math.sqrt,
            "rsqrt": lambda x: 1/math.sqrt(x), "neg": lambda x: -x, "erf": math.erf,
            "sin": math.sin, "cos": math.cos, "tanh": math.tanh,
            "square": lambda x: x*x, "reciprocal": lambda x: 1/x,
            "sigmoid": lambda x: 1/(1+math.exp(-x)),
            "relu": lambda x: max(x, 0),
            "silu": lambda x: x/(1+math.exp(-x)),
            "gelu": lambda x: 0.5*x*(1+math.erf(x/math.sqrt(2))),
        }.items():
            with self.subTest(name=name):
                expected = [fn(float(z)) for z in x]
                np.testing.assert_allclose(op(name, x), expected, rtol=2e-6, atol=1e-7)
        y = np.array([[2.0], [-1.0]], np.float32)
        for name, fn in {
            "add": lambda a, b: a+b, "sub": lambda a, b: a-b, "mul": lambda a, b: a*b,
            "div": lambda a, b: a/b, "minimum": min, "maximum": max,
            "eq": lambda a, b: a == b, "ne": lambda a, b: a != b, "gt": lambda a, b: a > b,
            "ge": lambda a, b: a >= b, "lt": lambda a, b: a < b, "le": lambda a, b: a <= b,
        }.items():
            with self.subTest(name=name):
                expected = [[fn(float(a), float(b[0])) for a in x] for b in y]
                np.testing.assert_array_equal(op(name, x, y), expected)
        np.testing.assert_array_equal(op("clamp", x, minimum=0.5, maximum=2.0), [0.5, .5, 1.75, 2])
        np.testing.assert_array_equal(op("where", x > 1.0, x, y), [[2, 2, 1.75, 3.25], [-1, -1, 1.75, 3.25]])
        z = np.array([-math.inf, math.nan, 0.0, math.inf], np.float32)
        for name, expected in (("isinf", [1, 0, 0, 1]), ("isnan", [0, 1, 0, 0]),
                               ("isfinite", [0, 0, 1, 0])):
            np.testing.assert_array_equal(op(name, z), expected)

    def test_logical(self):
        x = np.array([True, False, True, False])
        y = np.array([True, True, False, False])
        for name, expected in (("logical_and", x & y), ("logical_or", x | y),
                               ("logical_xor", x ^ y)):
            np.testing.assert_array_equal(op(name, x, y), expected)
        np.testing.assert_array_equal(op("logical_not", x), ~x)
        self.assertTrue(op("any", x))
        self.assertFalse(op("all", x))

    def test_integer_overflow(self):
        minimum = np.array([-2147483648], np.int32)
        negative = np.array([-1], np.int32)
        zero = np.zeros(1, np.int32)
        for name, args in (
            ("abs", (minimum,)), ("neg", (minimum,)), ("mul", (minimum, negative)),
            ("square", (minimum,)), ("add", (minimum, negative)),
            ("floor_div", (minimum, negative)), ("mod", (minimum, zero)),
            ("floor_div", (minimum, zero)), ("sum", (np.repeat(minimum, 2),)),
        ):
            with self.subTest(name=name), self.assertRaises(ArithmeticFault):
                op(name, *args)
        operands = np.array([-7, 5, -4, 15], np.int32)
        divisors = np.array([2, -2, -3, 4], np.int32)
        np.testing.assert_array_equal(op("floor_div", operands, divisors), [-4, -3, 1, 3])
        np.testing.assert_array_equal(op("mod", operands, divisors), [1, -1, -1, 3])

    def test_cast(self):
        x = np.array([0, -0.7, 1.55, -130, 259, 2147483648], np.float32)
        np.testing.assert_array_equal(op("cast", x, dtype="i8", saturate=True), [0, 0, 1, -128, 127, 127])
        np.testing.assert_array_equal(op("cast", x, dtype="i32", saturate=True)[-1], 2147483647)
        np.testing.assert_array_equal(op("cast", x, dtype="bool"), [False] + [True]*5)
        with self.assertRaises(ArithmeticFault):
            op("cast", x, dtype="i32")
        with self.assertRaises(ArithmeticFault):
            op("cast", np.array([np.nan], np.float32), dtype="i32", saturate=True)
        np.testing.assert_array_equal(op("cast", x, dtype="fp32"), x)
        np.testing.assert_array_equal(op("cast", x[:3], dtype="fp16"), x[:3].astype("f2"))
        np.testing.assert_array_equal(op("cast", np.array([True]), dtype="fp32"), [1])

    def test_generators(self):
        np.testing.assert_array_equal(op("arange", start=7, stop=-4, step=-3), [7, 4, 1, -2])
        np.testing.assert_array_equal(op("fill", shape=(2, 4), dtype="bool", value=True), True)
        np.testing.assert_array_equal(op("fill", shape=(3,), dtype="bf16", value=1.75), 1.75)
        np.testing.assert_array_equal(op("fill", shape=(), dtype="i32", value=-8), -8)


class MovementTest(unittest.TestCase):
    def test_shapes(self):
        x = np.arange(2*3*4, dtype=np.int32).reshape(2, 3, 4)
        y = Tensor.from_array(x, layout="column")
        for kind, opts, expected in (
            ("copy", {}, x),
            ("reshape", {"shape": (-1, 8)}, x.reshape(3, 8)),
            ("relayout", {"layout": "row"}, x),
            ("transpose", {"axes": (-1, 0, 1)}, x.transpose(2, 0, 1)),
            ("transpose", {}, x.transpose(2, 1, 0)),
            ("reverse", {"axes": (1, -1)}, x[:, ::-1, ::-1]),
            ("slice", {"starts": (-2, 1, -4), "ends": (3, 3, -1), "steps": (1, 1, 2)}, x[:, 1:, :-1:2]),
            ("pad", {"before": (0, 1, 0), "after": (1, 0, 2), "value": -1},
             np.pad(x, [(0, 1), (1, 0), (0, 2)], constant_values=-1)),
            ("repeat", {"axis": 1, "count": 2}, np.repeat(x, 2, axis=1)),
            ("unsqueeze", {"axis": -2}, x[:, :, None, :]),
            ("broadcast", {"shape": (2, 2, 3, 4)}, np.stack([x, x])),
        ):
            with self.subTest(kind=kind):
                np.testing.assert_array_equal(op(kind, y, **opts), expected)
        np.testing.assert_array_equal(op("squeeze", x[None, :, :, None, :]), x)
        np.testing.assert_array_equal(op("concat", y, x, axis=1), np.concatenate([x, x], axis=1))
        np.testing.assert_array_equal(op("stack", x, y, axis=-1), np.stack([x, x], axis=-1))

    def test_nan_payload_preserved(self):
        b = Builder()
        data = bytes.fromhex("817f 803f 0000 81ff")
        x = b.constant("x", Tensor(TensorType((2, 2), "bf16"), data))
        y = b.op("transpose", x)
        self.assertEqual(evaluate(b.finish(y), {})[y].data, bytes.fromhex("817f 0000 803f 81ff"))

    def test_gather_and_scatter(self):
        x = np.arange(6, dtype=np.float32).reshape(2, 3)
        ids = np.array([[2, 2, 0], [1, 0, 2]], dtype=np.int32)
        np.testing.assert_array_equal(op("gather", x, ids, axis=1), x[:, ids])
        np.testing.assert_array_equal(op("take_along_axis", x, ids, axis=1), [[2, 2, 0], [4, 3, 5]])
        np.testing.assert_array_equal(op("scatter_add", x, ids, x, axis=1), [[2, 1, 3], [7, 7, 10]])
        for invalid in (-1, 3):
            with self.assertRaises(ArithmeticFault):
                op("gather", x, np.array(invalid, np.int32), axis=1)


class ReductionTest(unittest.TestCase):
    def test_numerics(self):
        x = np.arange(24, dtype=np.float16).reshape(2, 3, 4)
        for kind in ("sum", "mean", "min", "max"):
            expected = getattr(np, kind)(x.astype("f4"), axis=(0, 2), keepdims=True)
            np.testing.assert_array_equal(op(kind, x, axes=(-1, 0), keepdims=True), expected)
        np.testing.assert_allclose(op("variance", x, axes=(0, 1), correction=1),
                                   x.astype("f4").var(axis=(0, 1), ddof=1))
        large = np.array([[1000, 999, -1000], [-np.inf]*3, [np.inf, 0, -np.inf]], np.float32)
        expected = [1000 + math.log1p(math.exp(-1)), -np.inf, np.inf]
        np.testing.assert_allclose(op("logsumexp", large, axes=(1,)), expected, rtol=1e-6)
        np.testing.assert_array_equal(op("argmax", x, axis=0), x.argmax(axis=0))
        np.testing.assert_array_equal(op("argmin", x, axis=1, keepdims=True), x.argmin(axis=1, keepdims=True))

    def test_topk_and_cumulative(self):
        x = np.array([3, 1, -2147483648, 1, 3], np.int32)
        np.testing.assert_array_equal(op("topk_indices", x, k=4), [0, 4, 1, 3])
        np.testing.assert_array_equal(op("topk_indices", x, k=2, largest=False), [2, 1])
        with self.assertRaises(ArithmeticFault):
            op("topk_indices", np.array([np.nan, 1], np.float32), k=1)
        x = np.array([1, 2, -5, 3], np.int8)
        np.testing.assert_array_equal(op("cumsum", x, reverse=True, exclusive=True), [0, -2, 3, 0])
        np.testing.assert_array_equal(op("cumsum", x), [1, 3, -2, 1])


class QuantizationTest(unittest.TestCase):
    def test_rounding_and_zero_points(self):
        x = np.array([[1, -1, 5], [3, 3, -7], [999, -999, 4]], np.float32)
        scales = np.array([2, 2, 2], np.float32)
        zero = np.array([0, -2, 1], np.int8)
        q = op("quantize", x, scales, zero)
        np.testing.assert_array_equal(q, [[0, -2, 3], [2, 0, -3], [127, -128, 3]])
        recovered = op("dequantize", q, scales, zero)
        np.testing.assert_array_equal(recovered, [[0, 0, 4], [4, 4, -8], [254, -252, 4]])
        for invalid in (0, -1, np.nan, np.inf):
            with self.assertRaises(ArithmeticFault):
                op("quantize", x, np.array(invalid, np.float32))

    def test_integer_requantization(self):
        values = np.array([-2147483648, -9, -7, -5, -3, -1, 0, 1, 3, 5, 7, 9, 2147483647], np.int32)
        for rounding in ("nearest_even", "floor"):
            for multiplier, shift in ((1, 1), (3, 0), (2147483647, 62), (19, 4)):
                with self.subTest(rounding=rounding, multiplier=multiplier, shift=shift):
                    expected = []
                    for x in values.tolist():
                        q, r = divmod(x * multiplier, 1 << shift)
                        if rounding == "nearest_even":
                            twice = r * 2
                            q += twice > 1 << shift or (twice == 1 << shift and q % 2 == 1)
                        expected.append(min(117, max(-5, q - 2)))
                    got = op("requantize", values, rounding=rounding, multiplier=multiplier,
                             shift=shift, zero_point=-2, minimum=-5, maximum=117)
                    np.testing.assert_array_equal(got, expected)


class NeuralTest(unittest.TestCase):
    def test_broadcast_matmul(self):
        x = np.arange(-12, 12, dtype=np.int8).reshape(2, 3, 4)
        w = np.arange(-10, 10, dtype=np.int8).reshape(5, 4)
        bias = np.arange(5, dtype=np.int32)
        y = op("matmul", x, w, bias, transpose_b=True, activation="relu")
        expected = np.maximum(np.matmul(x.astype("i4"), w.astype("i4").T) + bias, 0)
        np.testing.assert_array_equal(y, expected)
        with self.assertRaises(ArithmeticFault):
            op("matmul", x, w, np.array(2147483647, np.int32), transpose_b=True)

    def test_normalization_and_gating(self):
        x = np.linspace(-3, 3, 16, dtype=np.float32).reshape(2, 2, 4)
        scale = np.array([1, 2, 3, .5], np.float32)
        bias = np.array([1, -.5, 2, -3], np.float32)
        centered = x.astype("f8") - x.astype("f8").mean(axis=-1, keepdims=True)
        expected = centered / np.sqrt(np.mean(centered**2, axis=-1, keepdims=True) + 1e-5)
        np.testing.assert_allclose(op("layer_norm", x, scale, bias), expected*scale+bias, atol=2e-6)
        rms = np.sqrt((x.astype("f8")**2).mean(axis=(1, 2), keepdims=True) + .1)
        np.testing.assert_allclose(op("rms_norm", x, axis=1, epsilon=.1), x/rms, rtol=2e-6)
        exp = np.exp(x.astype("f8"))
        soft = exp/exp.sum(axis=-1, keepdims=True)
        np.testing.assert_allclose(op("softmax", x), soft, rtol=2e-6)
        np.testing.assert_allclose(op("log_softmax", x), np.log(soft), rtol=2e-6)
        np.testing.assert_allclose(op("swiglu", x, x), x**2/(1 + np.exp(-x)), rtol=2e-6)
        np.testing.assert_allclose(op("geglu", x, x), op("gelu", x) * x, atol=1e-6)

    def test_rope_tail_and_shapes(self):
        x = np.arange(12, dtype=np.float32).reshape(2, 6)
        cosine = np.array([0, 1], np.float32)
        sine = np.array([1, 0], np.float32)
        np.testing.assert_array_equal(op("rope", x, cosine, sine, width=4),
                                      [[-2, 1, 0, 3, 4, 5], [-8, 7, 6, 9, 10, 11]])
        np.testing.assert_array_equal(op("rope", x, cosine, sine, width=4, interleaved=True),
                                      [[-1, 0, 2, 3, 4, 5], [-7, 6, 8, 9, 10, 11]])

    def test_grouped_attention(self):
        rng = np.random.default_rng(2026)
        q = rng.normal(size=(2, 4, 3, 5)).astype("f4")
        k = rng.normal(size=(2, 2, 8, 5)).astype("f4")
        v = rng.normal(size=(2, 2, 8, 7)).astype("f4")
        mask = rng.random((1, 1, 3, 8)) > .3
        mask[:, :, 0] = False
        result = op("attention", q, k, v, mask, causal=True, window_left=2)
        expected = np.zeros_like(result)
        for b in range(2):
            for h in range(4):
                for row in range(3):
                    norm = 0
                    for col in range(3+row, 6+row):
                        if not mask[0, 0, row, col]:
                            continue
                        score = sum(float(q[b,h,row,t])*float(k[b,h//2,col,t]) for t in range(5))
                        weight = math.exp(score / math.sqrt(5))
                        expected[b,h,row] += weight*v[b,h//2,col]
                        norm += weight
                    if norm:
                        expected[b,h,row] /= norm
        np.testing.assert_allclose(result, expected, rtol=2e-6, atol=3e-7)
        additive = np.where(mask, np.float32(0), np.float32(-np.inf))
        same = op("attention", q, k, v, additive, causal=True, window_left=2)
        np.testing.assert_array_equal(same, result)

    def test_grouped_strided_convolution(self):
        rng = np.random.default_rng(87)
        x = rng.integers(-128, 128, (2, 6, 4, 7), dtype=np.int8)
        w = rng.integers(-128, 128, (8, 3, 3, 2), dtype=np.int8)
        bias = rng.integers(-1000, 1000, 8, dtype=np.int32)
        got = op("conv2d", x, w, bias, groups=2, stride=(2, 1),
                 padding=(1, 2, 3, 2), dilation=(2, 3), activation="relu")
        self.assertEqual(got.shape, (2, 8, 2, 8))
        expected = np.empty_like(got)
        for n, co, row, col in np.ndindex(got.shape):
            value = int(bias[co])
            for ci, i, j in np.ndindex(3, 3, 2):
                y = 2*row + 2*i - 1
                z = col + 3*j - 2
                if 0 <= y < 4 and 0 <= z < 7:
                    value += int(w[co, ci, i, j])*int(x[n, (co//4)*3+ci, y, z])
            expected[n, co, row, col] = max(value, 0)
        np.testing.assert_array_equal(got, expected)

    def test_pooling_edges(self):
        x = np.array([[[[-2, -3], [-4, -1]]]], np.float16)
        attrs = {"kernel": (2, 2), "padding": (1, 1, 0, 0)}
        np.testing.assert_array_equal(op("max_pool2d", x, **attrs)[0, 0], [[-2, -2], [-2, -1]])
        np.testing.assert_array_equal(op("avg_pool2d", x, **attrs)[0, 0], [[-2, -2.5], [-3, -2.5]])
        np.testing.assert_array_equal(op("avg_pool2d", x, include_pad=True, **attrs)[0, 0],
                                      [[-.5, -1.25], [-1.5, -2.5]])

    def test_limits_on_direct_returns(self):
        b = Builder()
        x = b.input("x", (3,), "i8")
        arg = Tensor.splat(b.type(x), 42)
        c = b.constant("c", arg)
        short = b.constant("short", Tensor.from_array([1, 2], dtype="i8"))
        limit = Limits(max_elements=2)
        for outputs in ((x,), (c,), (short, x), (short, c)):
            with self.subTest(outputs=outputs), self.assertRaises(InvalidIR):
                evaluate(b.finish(*outputs), {x: arg}, limits=limit)
        result = evaluate(b.finish(short), {x: arg}, limits=limit)
        np.testing.assert_array_equal(result[short].array(), [1, 2])

    def test_limits_and_observer(self):
        b = Builder()
        x = b.input("x", (2, 3))
        y = b.op("square", x)
        z = b.op("add", y, y)
        b.op("fill", shape=(300000000,), dtype="fp32", value=2)
        graph = b.finish(z, x)
        supplied = {x: Tensor.splat(TensorType((2, 3), "fp32"), 4)}
        with self.assertRaises(InvalidIR):
            evaluate(graph, supplied, limits=Limits(max_work=11))
        seen = []
        result = evaluate(graph, supplied, limits=Limits(max_work=12),
                          observe=lambda node, value: seen.append(node.name))
        self.assertEqual(seen, [y, z])
        np.testing.assert_array_equal(result[z].array(), 32)
        self.assertEqual(result[x], supplied[x])


if __name__ == "__main__":
    unittest.main()
