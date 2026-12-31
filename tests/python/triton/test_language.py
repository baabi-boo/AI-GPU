# SPDX-License-Identifier: Apache-2.0
"""Shape transformations, math primitives, diagnostic sites and dispatch identity."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import gc
import unittest
import weakref

import numpy as np

import aigpu_triton as gpu
import aigpu_triton.language as tl
from aigpu_cc import DType, InvalidIR, TensorType
from test_examples import saxpy


@gpu.jit
def rearrange(src, out):
    i = tl.program_id(0)
    col = tl.arange(0, 6)
    item = tl.load(src + i*6 + col).reshape(2, -1)
    first = item.trans()[1:, 0]
    left, right = tl.split(tl.join(first, item[-1, 0:3:2]))
    pairs = tl.interleave(left, right)
    scaled = tl.repeat(item, 2, 0)
    flipped = tl.flip(tl.permute(scaled, (1, 0)), (0, 1))
    shape = (3, 4)
    tl.static_assert(flipped.shape == shape and flipped.numel == 12)
    tl.static_assert(flipped.dtype.primitive_bitwidth == 32 and flipped.ndim == 2)
    merged = tl.cat(pairs, tl.reshape(flipped, (12,)))
    tl.store(out + i*16 + tl.arange(0, 16), merged)


@gpu.jit
def normalize(src, stats, normalized, top, count: tl.constexpr):
    row = tl.program_id(0)
    positions = tl.arange(0, count)
    vector = tl.load(src + row*count + positions)
    items = tl.stack((tl.mean(vector), tl.variance(vector, correction=1),
                      tl.logsumexp(vector), tl.max(vector), tl.min(vector)))
    tl.store(stats + row*len(items) + tl.arange(0, 5), items)
    rows = tl.concat((tl.layer_norm(vector), tl.rms_norm(vector),
                      tl.log_softmax(vector), tl.softmax(vector),
                      tl.cumsum(vector, reverse=True, exclusive=True)))
    tl.store(normalized + row*5*count + tl.arange(0, 5*count), rows)
    indices = tl.topk_indices(vector, 3, largest=False)
    tl.store(top + row*3 + tl.arange(0, 3), tl.take_along_axis(vector, indices))


@gpu.jit
def pointwise(src, out, flags, count: tl.constexpr):
    x = tl.load(src + tl.arange(0, count))
    a = tl.pow(tl.abs(x), -2)
    b = tl.sqrt(x**2)
    c = tl.exp2(tl.log2(abs(x)))
    d = tl.div(tl.multiply_add(x, 2.0, 3.0), 7.0)
    e = tl.minimum(tl.maximum(x, -1.0), 2.0)
    combined = tl.concat((a, b, c, d, e, tl.clamp(x, -1.0, 2.0)))
    tl.store(out + tl.arange(0, 6*count), combined)
    valid = tl.isfinite(x) & ~(tl.isnan(x) | tl.isinf(x))
    result = tl.stack((tl.any(~valid), tl.all(valid), tl.any((x >= 0) ^ (x < 0))))
    tl.store(flags + tl.arange(0, 3), result)


@gpu.jit
def grid3d(result, count: tl.constexpr, minimum: tl.constexpr = -2147483648):
    tl.static_assert(minimum == -2147483648)
    x, y, z = tl.program_id(0), tl.program_id(1), tl.program_id(2)
    width = tl.num_programs(axis=0)
    height = tl.num_programs(axis=1)
    depth = tl.num_programs(axis=2)
    start = tl.multiple_of((x + width*(y + z*height))*count, count)
    idx = tl.max_contiguous(start + tl.arange(0, count), count)
    bonus = (x << 5) | (y << 2) | z
    vals = ((((idx >> 2) & 127) ^ 9) + bonus + depth)
    tl.store(result + idx, vals)


@gpu.jit
def broadcast(left, right, out):
    row = tl.load(left + tl.arange(0, 3))
    col = tl.load(right + tl.arange(0, 4))
    a, b = tl.broadcast(tl.expand_dims(row, 0), col[:, None])
    cols = tl.broadcast_to(col.expand_dims(-1), (4, 3))
    tl.static_assert(b.shape == cols.shape)
    vector = tl.squeeze(tl.expand_dims(a * b + cols, (1, 3)), (1, 3))
    tl.store(out + tl.arange(0, 12), vector.reshape(-1))


class Language(unittest.TestCase):
    def test_axis_operations(self):
        x = np.arange(30, dtype="i4").reshape(5, 2, 3)
        target = TensorType((5, 16), DType.I32)
        actual = rearrange[5](x, target, launch=gpu.Reference())
        first = np.stack((x[:, 0, 1:], x[:, 1, ::2]), -1)
        flipped = np.repeat(x, 2, axis=1).transpose(0, 2, 1)[:, ::-1, ::-1]
        expected = np.concatenate((first.reshape(5, 4), flipped.reshape(5, 12)), axis=1)
        np.testing.assert_array_equal(actual.outputs["out"].array(), expected)

    def test_normalizations_and_scan(self):
        x = np.random.default_rng(400).normal(size=(4, 7)).astype("f4")
        types = tuple(TensorType((4, n), "fp32") for n in (5, 35, 3))
        actual = normalize[4](x, *types, 7, launch=gpu.Reference()).outputs
        mean = x.mean(1)
        variance = x.var(1)
        lse = np.log(np.exp(x).sum(1))
        stats = np.stack((mean, x.var(1, ddof=1), lse, x.max(1), x.min(1)), axis=-1)
        normalized = np.concatenate((
            (x-mean[:, None]) / np.sqrt(variance[:, None] + 1e-5),
            x / np.sqrt((x*x).mean(1, keepdims=True) + 1e-5),
            x-lse[:, None],
            np.exp(x-lse[:, None]),
            np.cumsum(x[:, ::-1], axis=1)[:, ::-1]-x,
        ), axis=1)
        np.testing.assert_allclose(actual["stats"].array(), stats, atol=1e-6)
        np.testing.assert_allclose(actual["normalized"].array(), normalized, atol=1e-6)
        np.testing.assert_array_equal(actual["top"].array(), np.sort(x)[:, :3])

    def test_elementwise_arithmetic(self):
        x = np.array([-2., -1.5, 0.5, 1., 8.], "f4")
        target = TensorType((6, 5), "fp32")
        report = pointwise[1](x, target, TensorType((3,), "bool"), 5, launch=gpu.Reference())
        clipped = np.clip(x, -1, 2)
        expected = np.stack((x**-2, abs(x), abs(x), (x*2+3)/7, clipped, clipped))
        np.testing.assert_allclose(report.outputs["out"].array(), expected, atol=1e-6)
        np.testing.assert_array_equal(report.outputs["flags"].array(), [False, True, True])

    def test_static_grid_and_index_ops(self):
        grid = gpu.Grid(3, 5, 4)
        expected = []
        for iteration in range(grid.size):
            x, y, z = grid.coordinates(iteration)
            self.assertEqual(grid.linear(x, y, z), iteration)
            for i in range(iteration*8, iteration*8+8):
                expected.append((((i >> 2) & 127) ^ 9) + (x << 5 | y << 2 | z) + 4)
        actual = grid3d[grid](TensorType((480,), "i32"), 8, launch=gpu.Reference())
        np.testing.assert_array_equal(actual.outputs["result"].array(), expected)

    def test_static_and_dynamic_broadcast(self):
        row = np.arange(3, dtype="f4")
        col = np.arange(4, dtype="f4")
        out = TensorType((4, 3), "fp32")
        actual = broadcast[1](row, col, out, launch=gpu.Reference())
        np.testing.assert_array_equal(actual.outputs["out"].array(), col[:, None]*(row+1))

    def test_language_surface(self):
        self.assertIn("dot", dir(tl))
        with self.assertRaises(AttributeError):
            _ = tl.unknown
        with self.assertRaises(gpu.LanguageError):
            tl.arange(0, 8)
        with self.assertRaisesRegex(gpu.LanguageError, "grid"):
            broadcast()
        for n in range(-80, 120):
            self.assertEqual(gpu.cdiv(n, 5), -((-n)//5))
        with self.assertRaises(InvalidIR):
            gpu.next_power_of_2(1 << 31)
        with self.assertRaises(InvalidIR):
            gpu.cdiv(2, True)


class Frontend(unittest.TestCase):
    example = """
        def apply(out, width: tl.constexpr, scale: tl.int32):
            i = tl.arange(0, width)
            tl.store(out + i, scale + i)
    """

    def test_lru_identity_and_ownership(self):
        kernel = gpu.from_source(self.example, entries=2)
        output = np.zeros(3, dtype="i4")
        pointer = weakref.ref(output)
        first = kernel.compile(1, output, 3, 2)
        del output
        gc.collect()
        self.assertIsNone(pointer())
        spec = TensorType((3,), "i32")
        with ThreadPoolExecutor(4) as threads:
            values = list(threads.map(lambda i: kernel.compile(1, spec, 3, i), range(12)))
        self.assertTrue(all(v is first for v in values))
        self.assertEqual(kernel.cache.statistics().hits, 12)
        kernel.compile(1, TensorType((4,), "i32"), 4, 0)
        kernel.compile(1, TensorType((5,), "i32"), 5, 0)
        self.assertEqual(kernel.cache.statistics().evictions, 1)
        rebuilt = kernel.compile(1, spec, 3, 4)
        self.assertEqual(first.key(), rebuilt.key())
        self.assertIsNot(first, rebuilt)
        kernel.cache.clear()
        self.assertEqual(kernel.cache.statistics().describe()["payload_bytes"], 0)
        kernel = gpu.from_source(self.example, payload_bytes=0)
        kernel.compile(1, spec, 3, 4)
        self.assertEqual(kernel.cache.statistics().skipped, 1)

    def test_rejects_unsupported_python(self):
        for text in (
            "import sys", "def method(self): return self", "while False: pass", "yield 1",
            "with x as y: pass", "x.__class__", "tl.add(**kwargs)", "x = {1: 2}",
            "global x", "del x", "return (lambda y: y)(0)",
        ):
            with self.subTest(text=text), self.assertRaises(InvalidIR):
                gpu.from_source("def main(x):\n    " + text)
        for source in (
            "def main(*a): pass", "def main(x=1): pass", "async def main(): pass",
            "def main(x: int): pass", "def main(launch): pass", "def main(tl): pass",
            "def main(x) -> int: pass", "def main(: pass", "def main(a, a): pass",
            "@lru_cache\ndef main(x): pass",
        ):
            with self.assertRaises(InvalidIR):
                gpu.from_source(source)

    def test_error_sites(self):
        code = """
            def check(out):
                for i in tl.static_range(7):
                    if i == 3:
                        tl.static_assert(False, "unsupported tile")
        """
        kernel = gpu.from_source(code, filename="source.py", first_line=10)
        with self.assertRaisesRegex(gpu.Diagnostic, "unsupported tile") as error:
            kernel.compile(1, TensorType((4,), "i32"))
        problem = error.exception
        self.assertEqual(problem.site.filename, "source.py")
        self.assertEqual(problem.site.line, 14)
        self.assertEqual(problem.stack, (("i", 3),))
        self.assertIn("i=3", str(problem))
        self.assertEqual(kernel.cache.statistics().entries, 0)

    def test_checked_binding(self):
        kernel = gpu.from_source(self.example)
        spec = TensorType((4,), "i32")
        for args in ((spec, 4), (spec, 4, "wrong"), (spec, True, 1), (spec, 4, 1, 1)):
            with self.assertRaises(InvalidIR):
                kernel.compile(1, *args)
        with self.assertRaisesRegex(InvalidIR, "multiple"):
            kernel.compile(1, spec, 4, 1, width=4)
        with self.assertRaisesRegex(InvalidIR, "unexpected kernel"):
            kernel.compile(1, spec, 4, 1, skip=True)
        compiled = kernel.compile(1, spec, 4, 1)
        with self.assertRaisesRegex(InvalidIR, "missing required"):
            compiled.inputs({})
        with self.assertRaisesRegex(InvalidIR, "unexpected runtime"):
            compiled.inputs({"scale": 1, "skip": True})
        with self.assertRaisesRegex(InvalidIR, "select Reference"):
            compiled.run({"scale": 1}, launch=None)
        with self.assertRaisesRegex(InvalidIR, "contiguous"):
            kernel.compile(1, np.arange(8, dtype="i4")[::2], 4, 1)

    def test_quotas(self):
        typ = TensorType((5,), "i32")
        for field in ("source_bytes", "syntax_nodes", "syntax_depth", "programs", "argument_bytes",
                      "constant_bytes", "block_elements", "tensor_elements", "index_elements",
                      "expressions", "definitions"):
            with self.subTest(field=field), self.assertRaisesRegex(InvalidIR, field.split("_")[0]):
                limits = replace(gpu.Limits(), **{field: 1})
                gpu.from_source(self.example, limits=limits).compile(2, typ, 5, 4)
        with self.assertRaisesRegex(InvalidIR, "loop_iterations"):
            gpu.from_source("def k(x):\n    for i in range(1000): pass",
                            limits=gpu.Limits(loop_iterations=1)).compile(1, typ)
        with self.assertRaisesRegex(InvalidIR, "memory_sites"):
            gpu.from_source(saxpy.source.code, limits=gpu.Limits(memory_sites=1)).compile(
                1, typ, typ, typ, 3, 5)
