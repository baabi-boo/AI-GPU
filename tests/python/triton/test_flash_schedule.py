# SPDX-License-Identifier: Apache-2.0
"""SPMD attention axis alignment, dynamic prefixes and measured schedule preparation."""

from dataclasses import replace
import json
import unittest

import numpy as np

import aigpu_triton as gpu
import aigpu_triton.language as tl
from aigpu_triton import tuning
from aigpu_cc import InvalidIR, rv64


@gpu.jit
def grouped(query, key, value, slopes, result, H: tl.constexpr, K: tl.constexpr, Q: tl.constexpr,
            N: tl.constexpr, D: tl.constexpr, V: tl.constexpr):
    p = tl.program_id(0)
    q = tl.load(query + p*H*Q*D + tl.arange(0, H*Q*D)).reshape((H, Q, D))
    k = tl.load(key + p*K*N*D + tl.arange(0, K*N*D)).reshape((K, N, D))
    v = tl.load(value + p*K*N*V + tl.arange(0, K*N*V)).reshape((K, N, V))
    slope = tl.load(slopes + tl.arange(0, H))
    bias = tl.alibi(slope, Q, N)
    out = tl.attention(q, k, v, bias, causal=True, window_left=3)
    tl.store(result + p*H*Q*V + tl.arange(0, H*Q*V), out.reshape((H*Q*V,)))


@gpu.jit
def matrix(q, k, v, output, query_length: tl.int32, key_length: tl.int32, empty: tl.constexpr):
    a = tl.load(q+tl.arange(0, 6)).reshape(3, 2)
    b = tl.load(k+tl.arange(0, 8)).reshape(4, 2)
    c = tl.load(v+tl.arange(0, 4)).reshape(4, 1)
    mask = tl.attention_mask(3, 4, causal=True, window_left=1, query_length=query_length,
                             key_length=key_length)
    result = tl.attention(a, b, c, mask, scale=.5, empty=empty)
    tl.store(output+tl.arange(0, 3), result.reshape(3))


@gpu.jit
def tokens(x, cosine, sine, output):
    p = tl.program_id(0)
    raw = tl.load(x+p*48+tl.arange(0, 48)).reshape(2, 3, 2, 4)
    c = tl.load(cosine+tl.arange(0, 3)).reshape(3, 1, 1)
    s = tl.load(sine+tl.arange(0, 3)).reshape(3, 1, 1)
    q = tl.rope(raw, c, s, width=2, interleaved=True)
    keep = tl.attention_mask(3, 3, window_left=1, window_right=0)
    out = tl.attention(q, q, raw, keep, token_major=True)
    tl.store(output+p*48+tl.arange(0, 48), out.reshape(48))


@gpu.jit
def biases(slope, result):
    x = tl.load(slope + tl.arange(0, 2))
    b = tl.alibi(x, 3, 4, symmetric=True)
    tl.store(result + tl.arange(0, 24), b.reshape(24))


def arguments(batch=2, h=4, groups=2, q=2, k=5, width=5, values=4):
    rng = np.random.default_rng(487)
    query = rng.standard_normal((batch, h, q, width)).astype("f4")
    keys = rng.standard_normal((batch, groups, k, width)).astype("f4")
    payload = rng.standard_normal((batch, groups, k, values)).astype("f4")
    slopes = np.arange(1, h+1, dtype=np.float32)/8
    out = np.full((batch, h, q, values), -1., dtype="f4")
    args = (query, keys, payload, slopes, out, h, groups, q, k, width, values)
    kv = np.arange(h)//(h//groups)
    dots = query.astype("f8") @ keys[:, kv].transpose(0, 1, 3, 2)
    delta = np.arange(k)[None, :] - (np.arange(q)[:, None]+k-q)
    masked = np.where((delta >= -3) & (delta <= 0), dots/np.sqrt(width)+slopes[:, None, None]*delta, -np.inf)
    weights = np.exp(masked-masked.max(axis=-1, keepdims=True))
    result = weights/weights.sum(axis=-1, keepdims=True) @ payload[:, kv]
    return args, result.astype("f4")


def application():
    args, expected = arguments(batch=1)
    configs = (
        gpu.Config(num_warps=2, backend="flash", query_heads=1, kv_tile=4, value_registers=1),
        gpu.Config(num_warps=3, backend="flash", query_heads=2, kv_tile=2,
                   value_registers=1, producers=1, num_stages=3, attention_fusion=False),
    )
    policy = tuning.Policy(tuning.Budget(builds=2, repetitions=1), tolerance=rv64.Tolerance(2e-5, 1e-6))
    bind = gpu.autotune(configs, key=["H", "Q", "D"], policy=policy)(grouped)
    bound = bind.bind(1, *args)
    test = tuning.Case.snapshot(bound.design, bound.arguments, expected={"result": expected})
    return bound, args, expected, tuning.Corpus(bound.design, [test])


class Tests(unittest.TestCase):
    def test_grouped(self):
        args, expected = arguments()
        grouped[2](*args, launch=gpu.Reference(writeback=True))
        np.testing.assert_allclose(args[4], expected, rtol=2e-5, atol=1e-6)
        with self.assertRaises(gpu.Diagnostic):
            grouped.compile(1, *args[:6], 3, *args[7:])

    def test_dynamic_prefixes(self):
        q = np.ones(6, dtype="f4")
        k = np.ones(8, dtype="f4")
        v = np.arange(4, dtype="f4")
        for empty in ("zero", "nan"):
            out = np.zeros(3, dtype="f4")
            matrix[1](q, k, v, out, 2, 2, empty, launch=gpu.Reference(writeback=True))
            np.testing.assert_allclose(out, [.5, 1., 0. if empty == "zero" else np.nan], equal_nan=True)
        with self.assertRaises(gpu.Diagnostic):
            matrix.compile(1, q, k, v, out, 3, 4, "unknown")

    def test_rotary_per_batch_and_token(self):
        x = np.random.default_rng(3).normal(size=(2, 2, 3, 2, 4)).astype("f4")
        c = np.array([1., 0., -1.], "f4")
        s = np.array([0., 1., 0.], "f4")
        output = np.zeros_like(x)
        tokens[2](x, c, s, output, launch=gpu.Reference(writeback=True))
        values = x.transpose(0, 1, 3, 2, 4)
        q = values.copy()
        q[..., 0] = values[..., 0]*c-values[..., 1]*s
        q[..., 1] = values[..., 1]*c+values[..., 0]*s
        dot = q @ q.swapaxes(-1, -2)/2
        i, j = np.indices((3, 3))
        dot[..., (j > i) | (j < i-1)] = -np.inf
        weights = np.exp(dot-dot.max(axis=-1, keepdims=True))
        expected = weights/weights.sum(axis=-1, keepdims=True) @ values
        np.testing.assert_allclose(output.transpose(0, 1, 3, 2, 4), expected, rtol=2e-5, atol=1e-6)

    def test_symmetric_bias(self):
        x = np.array([.5, 2.], "f4")
        out = np.zeros(24, "f4")
        biases[1](x, out, launch=gpu.Reference(writeback=True))
        i, j = np.indices((3, 4))
        np.testing.assert_array_equal(out.reshape(2, 3, 4), -np.abs(j-i-1)*x[:, None, None])

    def test_prepared_schedule(self):
        bound, args, expected, corpus = application()
        prepared = tuning.prepare(corpus)
        self.assertEqual(set(prepared.selection.selected), {0, 1})
        for index in range(2):
            report = tuning.Breakdown.compute(bound.design, index)
            stages = [stage for stage in report.plan.stages if stage.flash]
            self.assertEqual(len(stages), 1)
            online = stages[0].flash
            cost = next(s for s in report.stages if s.execution == "flash")
            self.assertEqual(cost.input_bytes, online.cost.traffic.reads)
            cfg = bound.design.space.configs[index]
            self.assertEqual(gpu.Config.parse(json.loads(json.dumps(cfg.describe()))), cfg)
            self.assertEqual(online.storage.slots, 2*index+1)
            observed = rv64.replay_flash(report.plan, corpus.cases[0].inputs)
            result = report.variant.outputs(observed.outputs)
            np.testing.assert_allclose(result["result"].array(), expected, rtol=2e-5, atol=1e-6)
            np.testing.assert_array_equal(args[4], np.full_like(expected, -1.))

    def test_pruning(self):
        base = gpu.Config(backend="flash", num_warps=3, producers=1, num_stages=3)
        expanded = tuning.expand(base=base, kv_tile=(2, 4), value_registers=(1, 2), query_heads=(1, 2))
        self.assertEqual(len(expanded), 8)
        for delta in (dict(query_heads=3), dict(kv_tile=6), dict(staging="both"),
                      dict(attention_fusion=0), dict(num_stages=4), dict(value_registers=9),
                      dict(acc_registers=8)):
            with self.assertRaises(InvalidIR):
                replace(base, **delta)
        with self.assertRaises(InvalidIR):
            gpu.Config(backend="wmma", query_heads=1)
