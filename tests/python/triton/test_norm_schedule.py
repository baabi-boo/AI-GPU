# SPDX-License-Identifier: Apache-2.0
"""Row reductions with shared parameter blocks and signed post-normalization casts."""

from dataclasses import replace
import json
import unittest

import numpy as np

import aigpu_triton as gpu
import aigpu_triton.language as tl
from aigpu_triton import tuning
from aigpu_cc import InvalidIR, Tensor, TensorType, lowp, norm, rv64


@gpu.jit
def quantized(x, residual, weight, bias, step, result, N: tl.constexpr):
    row = tl.program_id(0)
    feature = tl.arange(0, N)
    i = row*N + feature
    source = tl.load(x+i)
    skip = tl.load(residual+i)
    scale = tl.load(step+row)
    values = tl.layer_norm(source+skip, weight=weight, bias=bias+N-1-feature)
    out = tl.quantize(values, scale, -3, dtype=tl.int8)
    tl.store(result+i, out)


@gpu.jit
def residual_pack(x, weight, values, scales):
    row = tl.program_id(0)
    a = tl.load(x + row*30 + tl.arange(0, 30)).reshape(2, 15)
    y = tl.rms_norm(a, axis=0, weight=weight+1)
    v, s = tl.block_pack(y, "nvfp4")
    tl.store(values + row*16 + tl.arange(0, 16), v.reshape(16))
    tl.store(scales + row*2 + tl.arange(0, 2), s.reshape(2))


@gpu.jit
def shared(x, w, y, MODE: tl.constexpr):
    row = tl.program_id(0)
    i = row*5 + tl.arange(0, 5)
    a = tl.load(x + i)
    if MODE == "offset":
        result = tl.layer_norm(a, weight=w+row)
    elif MODE == "loaded":
        gain = tl.load(w + tl.arange(0, 5))
        result = tl.rms_norm(a, weight=gain+1.)
    elif MODE == "shape":
        result = tl.rms_norm(a, weight=w+tl.arange(0, 4))
    elif MODE == "bounds":
        result = tl.rms_norm(a, weight=w+2)
    else:
        result = tl.layer_norm(a, bias=w)
    tl.store(y + i, result)


@gpu.jit
def unsigned(x, scales, out, MODE: tl.constexpr):
    row = tl.program_id(0)
    i = row*12+tl.arange(0, 12)
    v = tl.load(x+i).reshape(3, 4)
    s = tl.load(scales+tl.arange(0, 4))
    if MODE == 0:
        encoded = tl.quantize(v, s, 127, dtype=tl.uint8)
        y = tl.dequantize(encoded, s, 127)
    elif MODE == 1:
        y = tl.dequantize(tl.quantize(v, s), s)
    elif MODE == 2:
        y = tl.dequantize(v, s)
    elif MODE == 3:
        y = tl.quantize(v, s, dtype=tl.int32)
    elif MODE == 4:
        y = tl.quantize(v, 1)
    else:
        y = tl.quantize(v, s, .5)
    tl.store(out+i, y.reshape(12))


def arguments(batch=3, width=11):
    rng = np.random.default_rng(1756)
    x = rng.normal(size=(batch, width)).astype("f4")
    r = rng.normal(size=x.shape).astype("f4")
    gain = rng.uniform(.6, 1.4, size=width).astype("f4")
    bias = rng.uniform(-.25, .25, size=width).astype("f4")
    step = rng.uniform(.008, .045, size=batch).astype("f4")
    out = np.full((batch, width), -1, "i1")
    a = (x+r).astype("f8")
    a -= np.mean(a, axis=-1, keepdims=True)
    f = a / np.sqrt(np.mean(a*a, axis=-1, keepdims=True)+1e-5)
    values = (f*gain+bias[::-1])/step[:, None]
    expected = np.clip(np.rint(values)-3, -128, 127).astype("i1")
    return (x, r, gain, bias, step, out, width), expected


def application():
    args, expected = arguments()
    candidates = (
        gpu.Config(num_warps=2, backend="norm", norm_order="ordered", norm_cache="stream"),
        gpu.Config(num_warps=4, backend="norm", norm_order="wide", norm_cache="input", row_warps=2),
    )
    policy = tuning.Policy(tuning.Budget(builds=2, repetitions=1))
    tuner = gpu.autotune(candidates, key=["N"], policy=policy)(quantized)
    app = tuner.bind(3, *args)
    test = tuning.Case.snapshot(app.design, app.arguments, expected={"result": expected})
    return app, args, expected, tuning.Corpus(app.design, [test])


class Tests(unittest.TestCase):
    def test_signed(self):
        args, expected = arguments()
        quantized[3](*args, launch=gpu.Reference(writeback=True))
        np.testing.assert_array_equal(args[5], expected)

    def test_suffix(self):
        x = np.random.default_rng(732).normal(size=(3, 2, 15)).astype("f4")
        gain = np.linspace(-1., 2., 31, dtype="f4")
        values = np.zeros((3, 2, 8), "u1")
        scales = np.zeros((3, 2, 1), "u1")
        residual_pack[3](x, gain, values, scales, launch=gpu.Reference(writeback=True))
        expected = x*gain[1:].reshape(2, 15)/np.sqrt(np.mean(x*x, axis=(1, 2), keepdims=True)+1e-5)
        raw = lowp.pack(Tensor.from_array(expected, TensorType(x.shape, "fp32")), "nvfp4")
        np.testing.assert_array_equal(values, raw.values.array())
        np.testing.assert_array_equal(scales, raw.scales.array())

    def test_shared_contract(self):
        x = np.arange(10, dtype="f4")
        y = np.zeros_like(x)
        w = np.linspace(.1, .8, 6, dtype="f4")
        for case in ("offset", "loaded", "shape", "bounds", "bias"):
            with self.subTest(case=case), self.assertRaises(gpu.Diagnostic):
                shared.compile(2, x, w, y, case)
        shared[1](x, w, y, "loaded", launch=gpu.Reference(writeback=True))
        np.testing.assert_allclose(y[:5], x[:5]*(w[:5]+1.)/np.sqrt(6.+1e-5), rtol=1e-6)
        np.testing.assert_array_equal(y[5:], 0.)

    def test_quantization(self):
        x = np.linspace(-20., 20., 24, dtype="f4").reshape(2, 3, 4)
        s = np.array([.125, .25, .5, 1.], "f4")
        for mode in range(2):
            y = np.zeros_like(x)
            unsigned[2](x, s, y, mode, launch=gpu.Reference(writeback=True))
            expected = np.clip(np.rint(x/s), -127-mode, 128-mode)*s
            np.testing.assert_array_equal(y, expected)
        for mode in range(2, 6):
            with self.assertRaises(gpu.Diagnostic):
                unsigned.compile(2, x, s, y, mode)

    def test_runtime_selection(self):
        app, _, expected, corpus = application()
        admission = tuning.prepare(corpus)
        self.assertEqual(set(admission.selection.selected), {0, 1})
        for index, config in enumerate(app.design.space.configs):
            report = tuning.Breakdown.compute(app.design, index)
            program = next(stage.norm for stage in report.plan.stages if stage.norm)
            cost = next(s for s in report.stages if s.execution == "norm")
            traffic = program.cost.traffic
            self.assertEqual(cost.input_bytes, traffic.global_bytes-traffic.result)
            self.assertTrue(program.problem.residual)
            self.assertIs(program.problem.output, norm.Output.INTEGER)
            self.assertEqual(gpu.Config.parse(json.loads(json.dumps(config.describe()))), config)
            replay = rv64.replay_scheduled(report.plan, corpus.cases[0].inputs)
            actual = report.variant.outputs(replay.outputs)["result"]
            np.testing.assert_array_equal(actual.array(), expected)

    def test_configuration(self):
        point = gpu.Config(backend="norm", num_warps=4, row_warps=2)
        axes = tuning.expand(base=point, norm_order=("ordered", "tree"), norm_cache=("stream", "input"),
                             residual_fusion=(True, False), quant_fusion=(True, False))
        self.assertEqual(len(axes), 16)
        for delta in (dict(row_warps=8), dict(norm_cache="local"), dict(norm_order=False),
                      dict(residual_fusion=0), dict(producers=1), dict(quant_fusion=0),
                      dict(num_stages=2), dict(backend="scalar"), dict(traversal="snake")):
            with self.subTest(delta=delta), self.assertRaises(InvalidIR):
                replace(point, **delta)


if __name__ == "__main__":
    unittest.main()
