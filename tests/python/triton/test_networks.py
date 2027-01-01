# SPDX-License-Identifier: Apache-2.0
"""Named associative operators, component provenance and ragged merge schedules."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import TensorType
import aigpu_triton as gpu
import aigpu_triton.language as tl
from aigpu_triton.sequence import (
    compose_complex, largest, prefix_logsumexp, prefix_norm, prefix_softmax, prefix_stats,
)

from test_inline import invoke


FOLDS = """@inline(effects="pure")
def combine(a, b):
    return a+b

def folds(x, starts, a,b,c,d,e,f, n:tl.constexpr):
    r = tl.arange(0,n)
    v=tl.load(x+r)
    head = tl.load(starts+r) > 0
    p = tl.associative_scan(v, 0, combine)
    q = tl.associative_scan(v, 0, combine_fn=combine, strategy="doubling", reverse=True)
    s = tl.segmented_scan(v,0,combine, head)
    t = tl.segmented_scan(v,-1,combine, head, reverse=True)
    u = tl.segmented_scan(v,0,combine, head, strategy="doubling")
    total = tl.reduce(v, None, combine)
    tl.store(a+r,p)
    tl.store(b+r,q)
    tl.store(c+r,s)
    tl.store(d+r,t)
    tl.store(e+r,u)
    tl.store(f,total)
"""


@gpu.jit
def statistics(x, logits, norm, mean, variance, lse, pooled,
               N: tl.constexpr, REVERSE: tl.constexpr, METHOD: tl.constexpr):
    i = tl.program_id(0)*N + tl.arange(0, N)
    v, w = tl.load(x+i), tl.load(logits+i)
    n = prefix_norm(v, 0, reverse=REVERSE, strategy=METHOD)
    m, var = prefix_stats(v, 0, reverse=REVERSE, strategy=METHOD)
    peak = prefix_logsumexp(w, 0, reverse=REVERSE, strategy=METHOD)
    weighted = prefix_softmax(w, v, 0, reverse=REVERSE, strategy=METHOD)
    tl.store(norm+i, n)
    tl.store(mean+i, m)
    tl.store(variance+i, var)
    tl.store(lse+i, peak)
    tl.store(pooled+i, weighted)


@gpu.jit
def ranked(x, arg, val, top, best, M: tl.constexpr, N: tl.constexpr):
    i = tl.arange(0, M*N)
    v = tl.reshape(tl.load(x+i), (M, N))
    ids = tl.reshape(i, (M, N))
    a, b = tl.reduce((v, ids), 0, largest, keep_dims=True)
    row = tl.arange(0, N)
    tl.store(val+row, tl.reshape(a, (N,)))
    tl.store(arg+row, tl.reshape(b, (N,)))
    c, d = tl.reduce((v, ids), None, largest)
    tl.store(top, c)
    tl.store(best, d)


@gpu.jit
def complex_filter(x, y, u, v, flags, real, imag, R: tl.constexpr, C: tl.constexpr,
                   reverse: tl.constexpr, scheme: tl.constexpr):
    row = tl.arange(0, R)
    offsets = row[:, None]*C + tl.arange(0, C)[None, :]
    a = tl.load(x+offsets)
    b = tl.load(y+offsets)
    c = tl.load(u+offsets)
    d = tl.load(v+offsets)
    reset = tl.load(flags+row)[:, None]
    _, _, out_real, out_imag = tl.segmented_scan((a,b,c,d), 0, compose_complex, reset,
                                                 reverse=reverse, strategy=scheme)
    tl.store(real+offsets, out_real)
    tl.store(imag+offsets, out_imag)


def reference(v, head, reverse):
    result = np.zeros_like(v)
    prev = 0
    for i in (reversed(range(v.size)) if reverse else range(v.size)):
        if head[i]:
            prev = 0
        prev += int(v[i])
        result[i] = prev
    return result


class Schedules(unittest.TestCase):
    def test_shapes_and_pairs(self):
        for n in (1, 2, 3, 7, 8, 16, 33, 123, 1024, (1 << 31)-1):
            reduce = gpu.Network("reduce", n)
            self.assertEqual(reduce.pairs, n-1)
            self.assertEqual(len(reduce.layers), (n-1).bit_length())
            tree = gpu.Network("associative_scan", n)
            self.assertLess(tree.pairs, 2*n)
            doubling = gpu.Network("segmented_scan", n, strategy="doubling")
            self.assertEqual(doubling.pairs, sum(n-(1 << i) for i in range((n-1).bit_length())))
            for step in (*reduce.layers, *tree.layers, *doubling.layers):
                for position in {0, step.pairs-1}:
                    left, right = step.operands(position)
                    self.assertTrue(0 <= left < right < step.extent)
                    if step.operation == "expand":
                        self.assertLess(left, step.extent//2)
                with self.assertRaises(ValueError):
                    step.operands(step.pairs)
        for kind, extent, method in [("reduce", 5, "doubling"), ("bad", 2, "tree"),
                                     ("segmented_scan", 0, "tree"), ("reduce", True, "tree")]:
            with self.assertRaises(ValueError):
                gpu.Network(kind, extent, strategy=method)

    def test_fold_networks(self):
        kernel = gpu.from_source(FOLDS)
        rng = np.random.default_rng(721)
        for n in (1, 2, 3, 4, 5, 7, 8, 9, 13, 16, 17, 33):
            x = rng.integers(-10, 10, size=n, dtype="i4")
            flags = (rng.random(n) > .55).astype("i4")
            args = [np.zeros_like(x) for _ in range(5)]
            result = kernel[1](x, flags, *args, np.zeros(1, "i4"), n, launch=gpu.Reference())
            c = result.compilation
            traces = c.calls.networks
            self.assertEqual(sum(len(tr.calls) for tr in traces), len(c.calls.calls))
            self.assertEqual([item.reverse for item in traces], [False, True, False, True, False, False])
            for item in traces:
                self.assertEqual(len(item.calls), len(item.network.layers))
                self.assertIsNone(item.owner)
                self.assertEqual(item.merges, item.network.pairs)
                self.assertEqual(item.network.extent, n)
            self.assertEqual(result.outputs["f"].array()[0], x.sum())
            for label, backward in (("a", False), ("b", True), ("c", False), ("d", True), ("e", False)):
                marker = flags if label in "cde" else np.zeros_like(flags)
                np.testing.assert_array_equal(result.outputs[label].array(), reference(x, marker, backward))
        with TemporaryDirectory() as folder:
            file = Path(folder)/"folds.json"
            gpu.Archive(c).write(file)
            result = invoke("inspect", file, "--format", "networks")
            self.assertEqual([entry["merges"] for entry in result], [item.merges for item in traces])

    def test_invalid_callback(self):
        code = """@inline(effects="pure")
def combine(x,y):
    return x+y

def k(x, r, N: tl.constexpr):
    idx = tl.arange(0,N)
    v = tl.load(x+idx)
    tl.store(r+idx, tl.associative_scan(v,0,combine))"""
        cases = (
            ('effects="pure"', 'effects="read"', "pure"),
            ("combine(x,y)", "combine(x)", "exactly 2"),
            ("combine(x,y)", "combine(x:tl.float16,y)", "expects"),
            ("combine(x,y)", "combine(x,*,y)", "positional"),
            ("x+y", "tl.program_id(0)+x+y", "pointwise"),
            ("x+y", "tl.sum(x,0)+y", "pointwise"),
            ("x+y", "x[0]+y", "lanes"),
            ("x+y", "x+x.shape[0]+y", "width"),
            ("x+y", "(x,y)", "one value per"),
            ("x+y", "(x+y).to(tl.float16)", "shape, dtype"),
            ("x+y", "0.", "shape, dtype"),
            ("v,0,combine", "v,0,tl.maximum", "inline"),
            ("v,0,combine", "(v,v[1:]),0,combine", "identical"),
            ("tl.associative_scan(v,0,combine)", "tl.segmented_scan(v,0,combine,v)", "boolean"),
        )
        t = TensorType((4,), "fp32")
        for old, new, issue in cases:
            with self.subTest(issue=issue, source=new), self.assertRaisesRegex(gpu.Diagnostic, issue):
                gpu.from_source(code.replace(old, new)).compile(1, t, t, 4)
        with self.assertRaisesRegex(gpu.Diagnostic, "exactly 2"):
            gpu.from_source(code.replace("combine(x,y)", "combine(x)")).compile(1, t, t, 1)

    def test_nested_restriction(self):
        code = """@inline
def pick(x):
    return x[0]
@inline(effects="pure")
def invalid(x,y):
    return pick(x)+y
def k(x,r):
    tl.store(r, tl.reduce(tl.load(x+tl.arange(0,4)),0,invalid))"""
        with self.assertRaises(gpu.Diagnostic) as caught:
            gpu.from_source(code).compile(1, TensorType((4,), "i32"), TensorType((1,), "i32"))
        self.assertEqual([name for name, _ in caught.exception.calls], ["invalid", "pick"])

    def test_high_rank(self):
        code = """@inline(effects="pure")
def add(x,y):
    return x+y
def k(x,r):
    i = tl.arange(0,60)
    shape = (1,1,2,5,1,3,2)
    v = tl.reshape(tl.load(x+i),shape)
    u = tl.associative_scan(v, 3, add)
    tl.store(r+i, tl.reshape(u,(60,)))"""
        x = np.arange(60, dtype="i4")
        expected = x.reshape(2, 5, -1).cumsum(axis=1).ravel()
        result = gpu.from_source(code)[1](x, np.zeros_like(x), launch=gpu.Reference())
        np.testing.assert_array_equal(result.outputs["r"].array(), expected)


class Operators(unittest.TestCase):
    def test_prefixes(self):
        rng = np.random.default_rng(372)
        rows, cols = 4, 11
        x = rng.normal(size=(rows, cols)).astype("f4")
        x[0, :] = 0.
        w = rng.normal(size=x.shape).astype("f4")
        w[1] *= 1.e3
        for reverse, method in [(True, "tree"), (False, "doubling")]:
            buffers = [np.zeros_like(x) for _ in range(5)]
            result = statistics[rows](x, w, *buffers, cols, reverse, method, launch=gpu.Reference())
            calls = result.compilation.calls
            self.assertEqual(len(calls.networks), 4)
            self.assertTrue(all(stage.owner is not None for stage in calls.networks))
            expected = {name: np.zeros_like(x) for name in result.outputs}
            for j in range(cols):
                active = slice(j, None) if reverse else slice(j+1)
                values = x[:, active].astype("f8")
                logits = w[:, active].astype("f8")
                expected["norm"][:, j] = np.linalg.norm(values, axis=1)
                expected["mean"][:, j] = values.mean(axis=1)
                expected["variance"][:, j] = values.var(axis=1)
                maxima = logits.max(axis=1)
                weights = np.exp(logits-maxima[:, None])
                expected["lse"][:, j] = maxima+np.log(weights.sum(axis=1))
                expected["pooled"][:, j] = (weights*values).sum(axis=1)/weights.sum(axis=1)
            for name, value in result.outputs.items():
                np.testing.assert_allclose(value.array(), expected[name], rtol=1.e-5, atol=1.e-6)

    def test_safe_norm(self):
        norm = gpu.from_source("""def k(x,r):
    i=tl.arange(0,5)
    tl.store(r+i,stable(tl.load(x+i),0))
""", helpers={"stable": prefix_norm})
        x = np.array([0., 1.e-30, -2.e-30, 1.e25, 2.e25], dtype="f4")
        expected = np.sqrt(np.cumsum(x.astype("f8")**2))
        out = norm[1](x, np.zeros_like(x), launch=gpu.Reference())
        np.testing.assert_allclose(out.outputs["r"].array(), expected, rtol=3.e-7)

    def test_top1(self):
        x = np.asarray([[2., 1., 3., 3.], [4., 1., 3., 2.], [4., 6., 3., 1.]], dtype="f4")
        m, n = x.shape
        result = ranked[1](x, np.zeros(n, "i4"), np.zeros(n, "f4"), np.zeros(1, "f4"),
                           np.zeros(1, "i4"), m, n, launch=gpu.Reference())
        np.testing.assert_array_equal(result.outputs["val"].array(), x.max(axis=0))
        np.testing.assert_array_equal(result.outputs["arg"].array(), x.argmax(axis=0)*n+np.arange(n))
        self.assertEqual(result.outputs["top"].array()[0], x.max())
        self.assertEqual(result.outputs["best"].array()[0], x.argmax())

    def test_complex_scan(self):
        rng = np.random.default_rng(0)
        n, c = 13, 3
        parts = [rng.integers(-2, 3, (n,c)).astype("f4")/2 for _ in range(4)]
        gates, shifts = parts[0]+1j*parts[1], parts[2]+1j*parts[3]
        reset = np.asarray([True, True, False, False, False, True, False, False, False, True, False, False, False])
        for reverse in (True, False):
            expected = np.zeros((n,c), "c16")
            state = 0.
            for i in (reversed(range(n)) if reverse else range(n)):
                state = shifts[i] if reset[i] else shifts[i]+state*gates[i]
                expected[i] = state
            for strategy in ("tree", "doubling"):
                result = complex_filter[1](*parts, reset, np.zeros_like(parts[0]),
                                           np.zeros_like(parts[0]), n, c, reverse, strategy,
                                           launch=gpu.Reference())
                actual = result.outputs["real"].array()+1j*result.outputs["imag"].array()
                np.testing.assert_allclose(actual, expected, atol=1.e-6, rtol=1.e-6)
                self.assertEqual(result.compilation.calls.networks[0].independent_axes, c)


if __name__ == "__main__":
    unittest.main()
