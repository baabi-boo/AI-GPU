# SPDX-License-Identifier: Apache-2.0
"""Static launch planning and the graph inventory used by the live simulator tests."""

from dataclasses import replace
import struct
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_cc.ir.maps import Formula
from aigpu_cc.ir.infer import (
    BINARY, COMPARISONS, FLOAT_UNARY, KINDS, LOGICAL, NUMERIC_UNARY, PREDICATES,
)
from aigpu_cc.passes import CapacityError, Optimization, StoragePolicy
from aigpu_cc.reference import evaluate
from aigpu_cc.rv64.plan import MAGIC, MAX_ARENA, Mode, Options, lower
from aigpu_cc.rv64.source import emit_source


def expanded(mode=Mode.GROUPED):
    return Options(
        optimization=Optimization(canonicalize=False, fold_constants=False, transpose_matmul=False,
                                  fuse_matmul=False, cse=False),
        storage=StoragePolicy(max_bytes=MAX_ARENA, alias_views=False),
        mode=mode,
        block=8,
        max_blocks=2,
    )


def suite(seed=8712):
    """One multi-entry image covering every operation, including nonuniform last warps."""
    rng = np.random.default_rng(seed)
    b = Builder("inventory")
    bindings = {}
    outputs = []

    def value(name, array, dtype="fp32", column=False):
        layout = "column" if column else "row"
        arg = Tensor.from_array(array, dtype=dtype, layout=layout)
        bindings[name] = arg
        return b.input(name, arg.type)

    def fp(name, shape, dtype="fp32", column=True):
        return value(name, rng.normal(size=shape) / 2, dtype, column)

    def op(*operands, **attrs):
        y = b.op(*operands, **attrs)
        outputs.append(y)
        return y

    x = value("x.2", np.arange(15).reshape(3, 5) / 7 + 0.25, column=True)
    v = value("v", [1.375, 0.5, -1.0, -0.25, 4.0])
    p = value("p", rng.random((3, 5)) > .5, "bool", True)
    q = value("q", [True, False, True, False, True], "bool")
    i = value("i", np.arange(-7, 8).reshape(3, 5), "i32", True)
    d = value("d", [2, -2, 3, -3, 5], "i32")
    for name in sorted(FLOAT_UNARY | PREDICATES | (NUMERIC_UNARY - {"clamp"})):
        op(name, x)
    for name in sorted((BINARY | COMPARISONS) - {"mod", "floor_div"}):
        op(name, x, v)
    for name in sorted(BINARY - {"div"}):
        op(name, i, d)
    for name in sorted(LOGICAL):
        op(name, p, q)
    op("logical_not", p)
    fields = Formula.build(2, [("mul", 0, 1), ("abs", 0), ("sub", 3, 2)])
    op("scalar_map", x, v, **fields.attributes)
    op("clamp", x, minimum=.375, maximum=1.5)
    op("clamp", i, minimum=-3, maximum=4)
    op("where", p, x, v)
    op("where", q, d, i)
    op("neg", i)
    op("abs", i)
    op("square", i)
    op("relu", i)
    op("cast", i, dtype="u8", saturate=True)
    op("cast", d, dtype="i32")
    op("cast", p, dtype="i8")
    op("cast", x, dtype="i32")
    op("cast", x, dtype="bool")
    for dtype in ("fp16", "bf16"):
        reduced = op("cast", x, dtype=dtype)
        op("cast", reduced, dtype="fp32")
        op("gelu", reduced)
    op("arange", start=9, stop=-9, step=-3)
    op("fill", shape=(2, 3), dtype="bf16", value=-2.375)
    op("fill", shape=(), dtype="i32", value=-2147483648)
    op("fill", shape=(3, 2, 3), dtype="bool", value=True)
    op("copy", x)
    op("relayout", x, layout="row")
    op("reshape", x, shape=(5, 3))
    t = op("unsqueeze", x, axis=1)
    op("squeeze", t)
    op("transpose", t, axes=(2, 0, 1))
    op("reverse", x, axes=(0, 1))
    op("broadcast", v, shape=(2, 3, 5))
    op("slice", i, starts=(0, 1), ends=(3, 5), steps=(2, 2))
    op("repeat", i, axis=1, count=3)
    op("pad", x, before=(1, 2), after=(2, 0), value=-2.0)
    op("stack", x, x, x, axis=1)
    op("concat", v, v, axis=0)
    origins = b.constant("starts", Tensor.from_array([[0], [4], [7]], dtype="i32"))
    op("block_load", d, origins, sizes=(5,), steps=(), tile=(4,), order=(0,))
    indices = value("indices", [[4, 4, 1], [0, 1, 3], [2, 3, 4]], "i32", True)
    op("gather", i, indices, axis=1)
    op("take_along_axis", x, indices, axis=1)
    op("scatter_add", i, indices, indices, axis=1)
    op("scatter_add", x, indices, fp("updates", (3, 3)), axis=1)
    for name in ("sum", "mean", "min", "max", "logsumexp", "variance"):
        kwargs = {"correction": 1} if name == "variance" else {}
        op(name, t, axes=(0, 2), keepdims=True, **kwargs)
        op(name, x, axes=(1,), **kwargs)
    op("sum", i)
    op("min", i, axes=(1,))
    op("max", d, keepdims=True)
    op("all", p, axes=(0,))
    op("any", p, axes=(1,))
    op("argmax", x, axis=0)
    op("argmin", i, axis=1, keepdims=True)
    op("cumsum", i, axis=0, exclusive=True, reverse=True)
    op("cumsum", x, axis=1)
    op("segmented_sum", x, p, v, axis=0, reverse=True, exclusive=True)
    op("topk_indices", indices, axis=1, k=3)
    op("topk_indices", x, axis=0, k=2, largest=False)

    scale = value("scale", [.01, .5, .75, .25, .01])
    zero = value("zero", [0, 1, 2, 3, 4], "i8")
    quantized = op("quantize", x, scale, zero)
    op("dequantize", quantized, scale, zero)
    op("requantize", i, multiplier=3, shift=1, zero_point=4)
    op("requantize", i, multiplier=5, shift=2, rounding="floor", dtype="u8")
    factors = op("block_scale", x, format="mxfp4")
    packed = op("block_quantize", x, factors, format="mxfp4")
    op("block_dequantize", packed, factors, format="mxfp4", length=5)
    op("dot_scaled", packed, factors, packed, factors, lhs_format="mxfp4", rhs_format="mxfp4",
       length=5, transpose_b=True)
    a = value("a", rng.integers(-8, 8, size=(2, 3, 5)), "i8", True)
    w = value("w", rng.integers(-8, 8, size=(1, 4, 5)), "i8")
    bias = value("bias", [1, -2, 3, 4], "i32")
    op("matmul", a, w, bias, transpose_b=True, activation="relu")
    compressed = value("compressed", np.arange(9).reshape(1, 3, 3)-4, "i8")
    selectors = value("selectors", [[[3, 3], [10, 3], [12, 3]]], "u8")
    op("dot_sparse", compressed, selectors, w, bias, transpose_b=True, activation="relu")
    op("matmul", x, x, transpose_a=True, activation="gelu")
    image = fp("image", (1, 4, 4, 5), "fp16")
    filters = fp("filters", (4, 2, 2, 2), "fp16")
    offset = value("offset", [0.0, 0.25, -.5, .1])
    op("conv2d", image, filters, offset, groups=2, dilation=(1, 2), stride=(2, 1),
       padding=(1, 1, 2, 0), activation="silu")
    geometry = dict(groups=2, dilation=(1, 2), stride=(2, 1), padding=(1, 1, 2, 0))
    grad = fp("dout", (1, 4, 3, 4))
    op("conv2d_dx", grad, filters, input_shape=b.type(image).shape, layout="column", **geometry)
    op("conv2d_dw", image, grad, filter_shape=b.type(filters).shape, **geometry)
    op("max_pool2d", image, kernel=(2, 2), stride=(2, 2), padding=(1, 1, 0, 0))
    op("avg_pool2d", image, kernel=(2, 3), padding=(1, 1, 0, 1))
    op("avg_pool2d", image, kernel=(2, 3), padding=(1, 0, 0, 0), include_pad=True)
    op("rms_norm", x, v)
    op("layer_norm", x, v, v)
    op("layer_norm", x, axis=0)
    op("normalize_apply", x, v, v, mode="layer_norm", affine=2, algorithm="tree")
    op("expert_mlp", x, fp("experts.up", (2, 5, 7)), fp("experts.down", (2, 7, 3)),
       fp("experts.logits", (3, 2)), router="selected", k=2, activation="relu")
    op("softmax", x)
    op("log_softmax", x, axis=0)
    op("swiglu", x, x)
    op("geglu", x, x)
    cosine = fp("cosine", (1, 2))
    sine = fp("sine", (1, 2))
    op("rope", x, cosine, sine, width=4, interleaved=True)
    op("rope", x, cosine, sine, width=4)
    query = fp("query", (1, 2, 3, 4))
    keys = fp("keys", (1, 1, 5, 4))
    vectors = fp("vectors", (1, 1, 5, 3))
    mask = value("mask", [[False] * 5, [True] * 5, [True, False, True, False, True]], "bool")
    op("attention", query, keys, vectors, mask, window_left=2, causal=True)
    op("attention", query, keys, vectors, v, window_right=1)
    return b.finish(*outputs), bindings


def projection():
    b = Builder("projection")
    x = b.input("a", (3, 5), "i8")
    w = b.input("b", (4, 5), "i8", "column")
    bias = b.constant("bias", Tensor.from_array([-1, 0, 1, 2], dtype="i32"))
    product = b.op("matmul", x, b.op("transpose", w))
    y = b.op("relu", b.op("add", product, bias))
    z = b.op("requantize", y, shift=2, name="out")
    values = {x: Tensor.splat(b.type(x), 2), w: Tensor.splat(b.type(w), 3)}
    return b.finish(z), values


class Planning(unittest.TestCase):
    def test_every_op(self):
        graph, values = suite()
        plan = lower(graph, expanded())
        self.assertEqual({s.operation.kind for s in plan.stages}, KINDS)
        expected = evaluate(graph, values)
        self.assertEqual(list(expected), list(graph.outputs))
        self.assertEqual(len(plan.stages), len(graph.nodes))
        source = emit_source(plan)
        self.assertEqual(source.count(b"__kernel void"), len(graph.nodes))
        self.assertNotIn(b"x.2", source)
        self.assertEqual(emit_source(lower(graph, expanded())), source)
        self.assertEqual(plan.digest(), lower(graph, expanded()).digest())
        self.assertEqual(Options.parse(decode_json(encode_json(plan.describe()["options"]))), expanded())

    def test_project(self):
        graph, inputs = projection()
        plan = lower(graph)
        self.assertEqual([s.operation.kind for s in plan.stages], ["matmul", "requantize"])
        self.assertEqual(plan.completions, 32)
        self.assertEqual(len(plan.batches), 1)
        self.assertEqual(struct.unpack_from("<6I", plan.descriptor()),
                         (MAGIC, 1, plan.scheduled.plan.nbytes, 32, 2, 0))
        self.assertEqual(plan.scheduled.plan.read(plan.scheduled.plan.pack(inputs), "a"), inputs["a"])
        self.assertIn(b"requantize(", emit_source(plan))
        self.assertIn(b"int64_t acc", emit_source(plan))
        self.assertEqual(evaluate(graph, inputs)["out"].data, bytes([7, 8, 8, 8] * 3))

    def test_grid_stride(self):
        for block in (8, 16, 24, 32, 48, 64):
            b = Builder()
            x = b.input("x", (247,), "i32")
            graph = b.finish(b.op("neg", b.op("abs", x)))
            plan = lower(graph, Options(mode="serial", block=block, max_blocks=2))
            self.assertEqual(len(plan.batches), 2)
            second = plan.stages[1]
            self.assertEqual(second.grid, 2)
            self.assertEqual(second.first_completion, block * 2)
            self.assertEqual(sum(second.thread_work(i) for i in range(2 * block)), 247)
            self.assertEqual(plan.work, 494)
            self.assertEqual(struct.unpack_from("<5I", plan.descriptor(), 44), (2, 2, block, 247, 0))
            with self.assertRaises(InvalidIR):
                second.thread_work(2 * block)

    def test_rejection(self):
        graph, _ = projection()
        with self.assertRaisesRegex(CapacityError, "scalar work"):
            lower(graph, Options(max_work=24))
        with self.assertRaisesRegex(CapacityError, "storage budget"):
            lower(graph, Options(storage=StoragePolicy(max_bytes=64)))
        for kw in (dict(max_blocks=0), dict(block=7), dict(block=9), dict(mode="automatic"),
                   dict(storage=StoragePolicy()), dict(max_work=False), dict(schedules=("no",)),
                   dict(schedules=("greedy", "greedy"))):
            with self.subTest(kw=kw), self.assertRaises(InvalidIR):
                Options(**kw)
        b = Builder()
        x = b.input("x", (1,), "fp32")
        with self.assertRaisesRegex(InvalidIR, "materialized"):
            lower(b.finish(b.op("copy", x)))
        with self.assertRaisesRegex(CapacityError, "64-operand"):
            lower(b.finish(b.op("concat", *([x] * 65))))
        y = x
        for _ in range(257):
            y = b.op("sin", y)
        with self.assertRaisesRegex(CapacityError, "256-kernel"):
            lower(b.finish(y), expanded())
        stage = lower(graph).stages[0]
        with self.assertRaises(InvalidIR):
            replace(stage, ordinal=0)


if __name__ == "__main__":
    unittest.main()
