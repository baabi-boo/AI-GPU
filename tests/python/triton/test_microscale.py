# SPDX-License-Identifier: Apache-2.0
"""Dynamic scales in the language and prepacked reusable right operands."""

from __future__ import annotations

import unittest

import numpy as np

from aigpu_cc import InvalidIR, Tensor, lowp, rv64
import aigpu_triton as gpu
import aigpu_triton.language as tl


@gpu.jit
def projection(x, weight, factors, residual, y, M: tl.constexpr, N: tl.constexpr, K: tl.constexpr,
               lhs_format: tl.constexpr = "e4m3", rhs_format: tl.constexpr = "e2m1"):
    row = tl.program_id(0)
    offset = tl.arange(0, K)
    a = tl.load(x + row * K + offset)
    activations, scales = tl.block_pack(a[None, :], lhs_format)
    width = tl.packed_width(K, rhs_format)
    groups = tl.scale_count(K, rhs_format)
    col = tl.arange(0, N)
    b = tl.load(weight + col[:, None] * width + tl.arange(0, width)[None, :])
    c = tl.load(factors + col[:, None] * groups + tl.arange(0, groups)[None, :])
    initial = tl.load(residual + row * N + col)
    tl.static_assert(activations.shape == (1, tl.packed_width(K, lhs_format)))
    tl.static_assert(scales.shape == (1, tl.scale_count(K, lhs_format)))
    result = tl.dot_scaled(activations, scales, lhs_format, b, c, rhs_format, initial[None, :],
                           length=K, transpose_b=True)
    tl.store(y + row * N + col, tl.reshape(result, (N,)), row < M)


@gpu.jit
def packing(x, values, scales, decoded, rows: tl.constexpr, cols: tl.constexpr, kind: tl.constexpr):
    offset = tl.arange(0, rows)[:, None] * cols + tl.arange(0, cols)[None, :]
    a = tl.load(x + offset)
    factors = tl.block_scale(a, kind, axis=0)
    packed = tl.block_quantize(a, factors, kind, axis=0)
    numbers = tl.block_dequantize(packed, factors, kind, rows, axis=0)
    width = tl.packed_width(rows, kind)
    count = tl.scale_count(rows, kind)
    tl.store(values + tl.arange(0, width)[:, None] * cols + tl.arange(0, cols)[None, :], packed)
    tl.store(scales + tl.arange(0, cols)[:, None] * count + tl.arange(0, count)[None, :], factors)
    tl.store(decoded + offset, numbers)


@gpu.jit
def self_dot(x, y, kind: tl.constexpr, axis: tl.constexpr, out: tl.constexpr):
    i = tl.arange(0, 4)
    offset = i[:, None] * 4 + i[None, :]
    raw, sf = tl.block_pack(tl.load(x + offset), kind, axis)
    result = tl.dot_scaled(raw, sf, kind, raw, sf, kind, transpose_b=True, out_dtype=out)
    tl.store(y + offset, result)


def operands(seed=31, m=3, n=5, k=37, lhs="mxfp8", rhs="mxfp4"):
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(m, k)).astype("f2")
    w = rng.normal(size=(n, k)).astype("f4")
    skip = rng.normal(size=(m, n)).astype("f4")
    left, right = lowp.pack(Tensor.from_array(x), lhs), lowp.pack(Tensor.from_array(w), rhs)
    expected = lowp.product(left, right).array() + skip
    return (x, right.values.array(), right.scales.array(), skip, np.empty_like(expected), m, n, k), expected


def encode_case(kind, seed=11):
    x = np.random.default_rng(seed).normal(size=(35, 3)).astype("f4")
    packed = lowp.pack(Tensor.from_array(x), kind, axis=0)
    result = (packed.values, packed.scales, packed.unpack())
    targets = tuple(np.zeros_like(t.array()) for t in result)
    return (x, *targets, *x.shape, kind), tuple(t.array() for t in result)


class Language(unittest.TestCase):
    def test_pack(self):
        for kind in lowp.Format:
            args, expected = encode_case(kind.value)
            report = packing[1](*args, launch=gpu.Reference(writeback=True))
            for observed, correct in zip(args[1:4], expected, strict=True):
                self.assertEqual(observed.tobytes(), correct.tobytes())
            self.assertEqual(report.compilation.input_names, ("x",))
            self.assertIn("block_quantize", [op.kind for op in report.compilation.graph.nodes])

    def test_product(self):
        for lhs in lowp.Format:
            for rhs in lowp.Format:
                args, expected = operands(lhs=lhs.value, rhs=rhs.value)
                result = projection[args[5]](*args, lhs.value, rhs.value, launch=gpu.Reference())
                self.assertEqual(result.outputs["y"].data, expected.tobytes())

    def test_aliases_and_archive(self):
        for alias in ("e2m1", "e2m3", "e3m2", "e4m3", "e5m2", "nvfp4"):
            x = np.eye(4, dtype="f4")
            y = np.zeros_like(x, dtype="f2")
            result = self_dot[1](x, y, alias, 1, tl.float16, launch=gpu.Reference())
            compiled = result.compilation
            archive = gpu.Archive.decode(gpu.Archive(compiled).encode()).variant
            self.assertEqual(archive.graph, compiled.graph)
            stages = rv64.lower(compiled.graph).stages
            self.assertEqual(sum(s.operation.kind == "dot_scaled" for s in stages), 1)
            self.assertEqual(result.outputs["y"].type.dtype.value, "fp16")

    def test_language_rejections(self):
        x, y = np.zeros((4, 4), "f4"), np.zeros((4, 4), "f2")
        for kind, axis, dtype in (("fp32", 1, tl.float16), ("mxfp4", -3, tl.float16),
                                  ("nvfp4", 1, tl.int32), ("mxfp4", 0, tl.float16)):
            with self.assertRaises(gpu.LanguageError):
                self_dot.compile(1, x, y, kind, axis, dtype)
        with self.assertRaises(InvalidIR):
            tl.packed_width(0, "mxfp4")
        with self.assertRaises(InvalidIR):
            tl.scale_count(999, "bad")
        with self.assertRaises(gpu.LanguageError):
            tl.block_pack(x, "nvfp4")
