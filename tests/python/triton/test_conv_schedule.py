# SPDX-License-Identifier: Apache-2.0
"""Per-program convolution groups, adjoints and measured-tuning declarations."""

from __future__ import annotations

import json
import unittest

import numpy as np

from aigpu_cc import InvalidIR, rv64
import aigpu_triton as gpu
import aigpu_triton.language as tl
from aigpu_triton import tuning


@gpu.jit
def adjoint(image, weights, offset, gradient, forward, dx, dw,
            N: tl.constexpr, GROUPS: tl.constexpr, TRANSPOSE: tl.constexpr):
    pid = tl.program_id(0)
    cin = 4 // GROUPS
    taps = 4 * cin * 2 * 2
    h = tl.conv_length(3, 2, stride=2, before=1)
    w = tl.conv_length(4, 2, dilation=2, after=1)
    r = tl.conv_remainder(3, 2, stride=2, before=1)
    tl.static_assert(h == 2 and w == 3)
    xi = pid*N*48 + tl.arange(0, N*48)
    wi = pid*taps + tl.arange(0, taps)
    yi = pid*N*4*h*w + tl.arange(0, N*4*h*w)
    bias = tl.load(offset + pid*4 + tl.arange(0, 4))
    wv = tl.reshape(tl.load(weights + wi), (4, cin, 2, 2))
    if TRANSPOSE:
        tl.static_assert(N == 1)
        pixels = tl.reshape(tl.load(image + xi), (4, 3, 4))
        dy = tl.reshape(tl.load(gradient + yi), (4, h, w))
    else:
        pixels = tl.reshape(tl.load(image + xi), (N, 4, 3, 4))
        dy = tl.reshape(tl.load(gradient + yi), (N, 4, h, w))
    y = tl.conv2d(pixels, wv, bias, groups=GROUPS, stride=(2, 1),
                  padding=(1, 0, 0, 1), dilation=(1, 2))
    if TRANSPOSE:
        xbar = tl.conv_transpose2d(dy, wv, groups=GROUPS, stride=(2, 1), output_padding=(r, 0),
                                   padding=(1, 0, 0, 1), dilation=(1, 2))
    else:
        xbar = tl.conv2d_dx(dy, wv, pixels.shape, groups=GROUPS, stride=(2, 1),
                            padding=(1, 0, 0, 1), dilation=(1, 2))
    wbar = tl.conv2d_dw(pixels, dy, wv.shape, groups=GROUPS, stride=(2, 1),
                        padding=(1, 0, 0, 1), dilation=(1, 2))
    tl.static_assert(y.shape == dy.shape)
    tl.static_assert(xbar.shape == pixels.shape)
    tl.static_assert(wbar.shape == wv.shape)
    tl.store(forward + yi, tl.reshape(y, (-1,)))
    tl.store(dx + xi, tl.reshape(xbar, (-1,)))
    tl.store(dw + wi, tl.reshape(wbar, (-1,)))


@gpu.jit
def projection(x, w, y, GROUPS: tl.constexpr, KIND: tl.constexpr, ACT: tl.constexpr):
    i = tl.arange(0, 12)
    a = tl.reshape(tl.load(x+i), (2, 2, 3))
    b = tl.reshape(tl.load(w+tl.arange(0, 4)), (2, 2, 1, 1))
    z = tl.conv2d(a, b, groups=GROUPS, activation=ACT, out_dtype=KIND)
    tl.store(y+i, tl.reshape(z, (-1,)))


def arguments(programs=1, n=1, groups=2, transpose=False):
    rng = np.random.default_rng(678)

    def feed(shape, dtype="f2"):
        return rng.integers(-4, 5, size=(programs, *shape)).astype(dtype)/4

    x = feed((n, 4, 3, 4))
    weights = feed((4, 4//groups, 2, 2))
    bias = feed((4,), "f4")
    dy = feed((n, 4, 2, 3))
    y = np.zeros_like(dy, dtype="f4")
    dx = np.zeros_like(x, dtype="f4")
    dw = np.zeros_like(weights, dtype="f4")
    for p, b, f, h, w in np.ndindex(y.shape):
        y[p, b, f, h, w] = bias[p, f]
        for c, i, j in np.ndindex(weights.shape[2:]):
            row, col = 2*h+i-1, w+2*j
            if 0 <= row < 3 and col < 4:
                source = p, b, c+(f//(4//groups))*(4//groups), row, col
                tap = p, f, c, i, j
                target = p, b, f, h, w
                y[target] += x[source]*weights[tap]
                dx[source] += dy[target]*weights[tap]
                dw[tap] += dy[target]*x[source]
    expected = {"forward": y, "dx": dx, "dw": dw}
    outputs = tuple(np.full_like(v, -111) for v in expected.values())
    return (x, weights, bias, dy, *outputs, n, groups, transpose), expected


def application():
    args, expected = arguments()
    configs = (
        gpu.Config(num_warps=1, backend="conv", staging="direct", conv_order="outer"),
        gpu.Config(num_warps=2, backend="conv", staging="both", producers=1, num_stages=2),
    )
    choice = gpu.autotune(configs, ["N", "GROUPS"], policy=tuning.Policy(
        tuning.Budget(builds=2, repetitions=1)))(adjoint)
    bound = choice.bind(1, *args)
    case = tuning.Case.snapshot(bound.design, bound.arguments, expected=expected)
    return bound, args, expected, tuning.Corpus(bound.design, [case])


class Convolutions(unittest.TestCase):
    def test_independent(self):
        for p, n, g, tr in ((1, 2, 1, False), (3, 1, 4, True), (2, 2, 2, False)):
            args, expected = arguments(p, n, g, tr)
            result = adjoint[p](*args, launch=gpu.Reference(writeback=True))
            for actual, want in zip(args[4:7], expected.values(), strict=True):
                np.testing.assert_array_equal(actual, want)
            linked = [op for op in result.compilation.graph.nodes if op.kind.startswith("conv2d")]
            self.assertEqual(len(linked), 3)
            self.assertTrue(all(op.options["groups"] == p*g for op in linked))
            archive = gpu.Archive.decode(gpu.Archive(result.compilation).encode())
            self.assertEqual(archive.variant.graph, result.compilation.graph)

    def test_projection(self):
        for dtype, out, kind in (("f2", "f2", tl.float16), ("i1", "i4", tl.int32)):
            x = np.arange(-4, 8, dtype=dtype).reshape(2, 6)
            weights = np.asarray([[2, 1], [-2, 1]], dtype=dtype)
            y = np.zeros((2, 6), dtype=out)
            projection[1](x, weights, y, 1, kind, "relu", launch=gpu.Reference(writeback=True))
            np.testing.assert_array_equal(y, np.maximum(0, weights.astype(out) @ x.astype(out)))
            for groups, name, activation in ((2, kind, "none"), (1, kind, "arbitrary"),
                                             (1, tl.int8, "relu")):
                with self.assertRaises(gpu.LanguageError):
                    projection.compile(1, x, weights, y, groups, name, activation)

    def test_plans(self):
        bound, args, expected, corpus = application()
        selection = tuning.select(bound.design)
        self.assertEqual(set(selection.selected), {0, 1})
        for i in selection.selected:
            self.assertEqual(selection.forecast(i).matrix_stages, 3)
            report = tuning.Breakdown.compute(bound.design, i)
            programs = [s.conv for s in report.plan.stages if s.conv]
            numbers = [s for s in report.stages if s.execution == "conv"]
            self.assertEqual(len(programs), 3)
            for p, row in zip(programs, numbers, strict=True):
                self.assertEqual(row.input_bytes, p.cost.global_bytes)
                self.assertEqual(p.grid.producers, i)
                self.assertEqual(p.mapping.order.value, ("outer", "spatial")[i])
            replay = rv64.replay_scheduled(report.plan, corpus.cases[0].inputs)
            for name, output in report.variant.outputs(replay.outputs).items():
                np.testing.assert_array_equal(output.array(), expected[name])
        self.assertTrue(all((v == -111).all() for v in args[4:7]))

    def test_controls(self):
        option = gpu.Config(backend="conv", conv_order="outer")
        self.assertEqual(option, gpu.Config.parse(json.loads(json.dumps(option.describe()))))
        for control in (dict(backend="conv", conv_order=""), dict(backend="wmma", conv_order="outer"),
                        dict(backend="conv", group_rows=2), dict(backend="conv", producers=2)):
            with self.assertRaises(InvalidIR):
                gpu.Config(**control)
        with self.assertRaises(gpu.LanguageError):
            tl.conv2d(None, None)
