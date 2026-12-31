# SPDX-License-Identifier: Apache-2.0
"""Independent NumPy comparisons of complete kernels."""

import unittest

import numpy as np

import aigpu_triton as gpu
import aigpu_triton.language as tl
from aigpu_cc import Tensor, TensorType, rv64


@gpu.jit
def saxpy(x, y, result, alpha: tl.float32, count: tl.constexpr, BLOCK: tl.constexpr = 32):
    base = tl.program_id(0) * BLOCK
    offsets = base + tl.arange(0, BLOCK)
    keep = offsets < count
    a = tl.load(x + offsets, mask=keep, other=0)
    b = tl.load(y + offsets, keep, 0)
    tl.store(result + offsets, a * alpha + b, mask=keep)


@gpu.jit()
def matmul(a, b, bias, result, M: tl.constexpr, N: tl.constexpr, K: tl.constexpr, *,
           BM: tl.constexpr = 8, BN: tl.constexpr = 8, BK: tl.constexpr = 16):
    row_start = tl.program_id(1) * BM
    col_start = tl.program_id(0) * BN
    left = tl.make_block_ptr(a, (M, K), (K, 1), (row_start, 0), (BM, BK), (1, 0))
    right = tl.make_block_ptr(b, (K, N), (N, 1), (0, col_start), (BK, BN), (1, 0))
    if a.dtype.element_ty == tl.int8 or a.dtype.element_ty == tl.uint8:
        accumulator = tl.zeros((BM, BN), dtype=tl.int32)
    else:
        accumulator = tl.zeros((BM, BN), dtype=tl.float32)
    for chunk in tl.static_range(0, tl.cdiv(K, BK)):
        x = tl.load(left, boundary_check=(0, 1), padding_option="zero")
        y = tl.load(right, boundary_check=(0, 1))
        accumulator = tl.dot(x, y, accumulator)
        left = tl.advance(left, (0, BK))
        right = right.advance((BK, 0))
    col = col_start + tl.arange(0, BN)
    acc = accumulator + tl.load(bias + col, col < N, 0)[None, :]
    target = tl.make_block_ptr(base=result, shape=(M, N), strides=(N, 1), offsets=(row_start, col_start),
                               block_shape=(BM, BN), order=(1, 0))
    tl.store(target, tl.relu(acc), boundary_check=(0, 1))


@gpu.jit
def probabilities(x, output, indices, width: tl.constexpr, block: tl.constexpr):
    tl.static_assert(width <= block, "block too short for a row")
    col = tl.arange(0, block)
    row = tl.program_id(0)
    off = row * width + col
    values = tl.load(x + off, col < width, -float("inf")).to(tl.float32)
    peak = tl.max(values, axis=0)
    exponentials = tl.exp(values - peak)
    norm = tl.sum(exponentials, axis=0)
    tl.store(output + off, exponentials / norm, col < width)
    tl.store(indices + row, tl.argmax(values, 0))


@gpu.jit
def histogram(initial, increments, previous, *, count: tl.constexpr, width: tl.constexpr,
              bins: tl.constexpr):
    lanes = tl.program_id(0) * width + tl.arange(0, width)
    active = lanes < count
    value = tl.load(increments + lanes, active, 0)
    result = tl.atomic_add(initial + (lanes * 4 + 1) % bins, value, mask=active)
    tl.store(previous + lanes, result, mask=active)


@gpu.jit
def vector_copy(x, result, size: tl.constexpr):
    indices = tl.arange(0, size)
    tl.store(result + indices, tl.load(x + indices))


def product(seed=122, m=11, n=13, k=19, kind="i1"):
    rng = np.random.default_rng(seed)
    a = rng.integers(-7 if kind != "u1" else 0, 7, (m, k)).astype(kind)
    b = rng.integers(-6 if kind != "u1" else 0, 6, (k, n)).astype(kind)
    target = "f4" if a.dtype.kind == "f" else "i4"
    bias = rng.integers(-10, 10, n).astype(target)
    expected = np.maximum(a.astype(target) @ b.astype(target) + bias, 0)
    return (a, b, bias, np.empty_like(expected), m, n, k), expected


def grid(meta):
    return gpu.cdiv(meta["N"], meta["BN"]), gpu.cdiv(meta["M"], meta["BM"])


def counts(seed, bins, count):
    rng = np.random.default_rng(seed)
    increments = rng.integers(-10, 11, count, dtype=np.int32)
    values = rng.integers(-50, 50, bins, dtype=np.int32)
    current = values.copy()
    previous = []
    for i, delta in enumerate(increments):
        target = (i * 4 + 1) % bins
        previous.append(current[target])
        current[target] += delta
    return (values, increments, np.zeros_like(increments)), (current, previous)


class Programs(unittest.TestCase):
    def test_masked_vectors(self):
        for size in (1, 7, 31, 32, 33, 65, 1199):
            x = np.arange(size, dtype="f4") - 31
            y = np.linspace(-1, 1, size, dtype="f4")
            result = np.zeros_like(x)
            launch = gpu.Reference(writeback=True)
            report = saxpy[lambda meta: (gpu.cdiv(meta["count"], meta["BLOCK"]),)](
                x, y, result, 3, size, launch=launch)
            self.assertEqual(report.target, "reference")
            self.assertTrue(report.copied)
            self.assertEqual(report.compilation.input_names, ("x", "y", "alpha"))
            self.assertEqual(report.compilation.output_names, ("result",))
            self.assertEqual(report.compilation.effects[0].active, size)
            np.testing.assert_array_equal(result, 3*x + y)
            np.testing.assert_array_equal(result, report.outputs["result"].array())

    def test_block_products(self):
        rng = np.random.default_rng(771)
        for kind in ("i1", "u1", "f2", "f4"):
            for i in range(5):
                m, n, k = map(int, rng.integers(1, 23, 3))
                args, expected = product(77 + i, m, n, k, kind)
                actual = matmul[grid](*args, launch=gpu.Reference())
                np.testing.assert_array_equal(actual.outputs["result"].array(), expected)
                instance = actual.compilation
                self.assertEqual(instance.signature.meta["BM"], 8)
                self.assertEqual(len(instance.transfers), 2 * gpu.cdiv(k, 16))
                self.assertEqual(instance.describe()["operations"]["matmul"], gpu.cdiv(k, 16))
                self.assertEqual(instance.transfers[0].origin(0), (0, 0))
                self.assertEqual(instance.transfers[1].shape, (16, 8))
                self.assertEqual(instance.effects[-1].unique, m*n)
                self.assertTrue(instance.effects[-1].active == m*n)
                self.assertIn("tensor.func @matmul", instance.text())
                self.assertNotIn("result", instance.input_names)

    def test_stable_row_softmax(self):
        rng = np.random.default_rng(31)
        for n in (1, 7, 16, 67):
            x = (15*rng.normal(size=(6, n)) + 1000).astype("f4")
            out = TensorType(x.shape, "fp32")
            indices = TensorType((6,), "i32")
            report = probabilities[6](x, out, indices, n, gpu.next_power_of_2(n), launch=gpu.Reference())
            exp = np.exp(x - x.max(axis=1, keepdims=True))
            np.testing.assert_allclose(report.outputs["output"].array(), exp/exp.sum(axis=1, keepdims=True),
                                       atol=2e-7, rtol=2e-6)
            np.testing.assert_array_equal(report.outputs["indices"].array(), x.argmax(axis=1))

    def test_atomic_add(self):
        for bins in (1, 2, 3, 5, 8, 11, 50):
            args, (total, old) = counts(81, bins, 29)
            report = histogram[4](*args, count=29, width=8, bins=bins, launch=gpu.Reference())
            np.testing.assert_array_equal(report.outputs["initial"].array(), total)
            np.testing.assert_array_equal(report.outputs["previous"].array(), old)
            self.assertEqual(report.compilation.effects[1].action, "atomic_add")

    def test_materialized_identity_and_layout(self):
        for dtype in ("fp32", "fp16", "bf16", "i8", "i32", "u8"):
            for layout in ("row", "column"):
                source = Tensor.from_array(np.arange(35).reshape(7, 5), dtype=dtype, layout=layout)
                compiled = vector_copy.compile(1, source.type, source.type, 35)
                report = compiled.run({"x": source}, launch=gpu.Reference())
                self.assertEqual(report.outputs["result"], source)
                plan = rv64.lower(compiled.graph, gpu.default_options(compiled))
                self.assertTrue(plan.stages)
