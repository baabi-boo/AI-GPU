# SPDX-License-Identifier: Apache-2.0
"""Sparse block products with checked selectors and independent accumulation."""

from __future__ import annotations

import json
import unittest

import numpy as np

from aigpu_cc import InvalidIR, Tensor, rv64, sparse
import aigpu_triton as gpu
import aigpu_triton.language as tl
from aigpu_triton import tuning


@gpu.jit
def compressed(x, w, masks, bias, y, M: tl.constexpr, N: tl.constexpr, K: tl.constexpr):
    rows = tl.arange(0, M)
    cols = tl.arange(0, N)
    depth = tl.arange(0, K)
    inputs = tl.load(x + rows[:, None] * K + depth[None, :])
    width = tl.sparse_width(K)
    groups = tl.sparse_groups(K)
    value = tl.load(w + cols[:, None] * width + tl.arange(0, width)[None, :])
    tag = tl.load(masks + cols[:, None] * groups + tl.arange(0, groups)[None, :])
    skip = tl.load(bias + cols)
    product = tl.dot_sparse(value, tag, inputs, skip, transpose_b=True, transpose_out=True)
    tl.static_assert(product.shape == (M, N))
    tl.store(y + rows[:, None] * N + cols[None, :], product)


@gpu.jit
def batched(w, masks, x, y, out: tl.constexpr):
    batch = tl.arange(0, 2)[:, None, None]
    row = tl.arange(0, 3)[None, :, None]
    axis = tl.arange(0, 4)[None, None, :]
    left = tl.load(w + batch * 6 + row * 2 + tl.arange(0, 2)[None, None, :])
    tags = tl.load(masks + batch * 3 + row)
    right = tl.load(x + batch * 16 + tl.arange(0, 4)[None, :, None] * 4 + axis)
    result = tl.dot_sparse(left, tags, right, out_dtype=out)
    tl.store(y + batch * 12 + row * 4 + axis, result)


def arguments(m=4, n=5, k=19, dtype="f2"):
    rng = np.random.default_rng(897)
    low = 0 if dtype == "u1" else -8
    x = rng.integers(low, 9, size=(m, k)).astype(dtype)
    w = rng.integers(low, 9, size=(n, k)).astype(dtype)
    target = "f4" if dtype == "f2" else "i4"
    if target == "f4":
        x *= .125
    packed = sparse.pack(Tensor.from_array(w), mode="magnitude")
    bias = np.arange(n, dtype=target)
    expected = x.astype(target) @ packed.unpack().array().astype(target).T + bias
    y = np.full_like(expected, -321)
    return (x, packed.values.array(), packed.masks.array(), bias, y, m, n, k), expected


def application():
    args, expected = arguments()
    configs = (
        gpu.Config(num_warps=1, backend="sparse", staging="direct"),
        gpu.Config(num_warps=2, backend="sparse", staging="both", producers=1, num_stages=2),
    )
    tuner = gpu.autotune(configs, ["M", "N", "K"], policy=tuning.Policy(
        tuning.Budget(builds=2, repetitions=1)))(compressed)
    bound = tuner.bind(1, *args)
    case = tuning.Case.snapshot(bound.design, bound.arguments, expected={"y": expected})
    return bound, args, expected, tuning.Corpus(bound.design, [case])


class Language(unittest.TestCase):
    def test_ragged_k(self):
        for k, dt in ((1, "i1"), (3, "u1"), (4, "f2"), (7, "i1"), (33, "f2")):
            args, expected = arguments(k=k, dtype=dt)
            self.assertEqual(args[1].shape[-1], tl.sparse_width(k))
            self.assertEqual(args[2].shape[-1], tl.sparse_groups(k))
            result = compressed[1](*args, launch=gpu.Reference(writeback=True))
            np.testing.assert_array_equal(args[4], expected)
            graph = result.compilation.graph
            self.assertIn("dot_sparse", [node.kind for node in graph.nodes])
            reopened = gpu.Archive.decode(gpu.Archive(result.compilation).encode())
            self.assertEqual(reopened.variant.graph, graph)

    def test_batched_and_narrow(self):
        weights = np.arange(24, dtype="f2").reshape(2, 3, 4)
        packed = sparse.pack(Tensor.from_array(weights), mode="magnitude")
        x = np.arange(32, dtype="f2").reshape(2, 4, 4)
        y = np.zeros((2, 3, 4), dtype="f2")
        args = packed.values.array(), packed.masks.array(), x, y
        batched[1](*args, tl.float16, launch=gpu.Reference(writeback=True))
        np.testing.assert_array_equal(y, packed.unpack().array() @ x)
        with self.assertRaises(gpu.LanguageError):
            batched.compile(1, *args, tl.int32)
        with self.assertRaises(gpu.LanguageError):
            batched.compile(1, args[0], args[1].astype("i1"), x, y, tl.float16)

    def test_tunable(self):
        bound, args, expected, corpus = application()
        choice = tuning.select(bound.design)
        self.assertEqual(set(choice.selected), {0, 1})
        self.assertEqual(len(corpus.cases), 1)
        for i in choice.selected:
            self.assertEqual(choice.forecast(i).matrix_stages, 1)
            breakdown = tuning.Breakdown.compute(bound.design, i)
            operations = [s for s in breakdown.plan.stages if s.sparse]
            self.assertEqual(len(operations), 1)
            prediction = next(s for s in breakdown.stages if s.execution == "sparse")
            traffic = operations[0].sparse.cost
            self.assertEqual(prediction.input_bytes, traffic.global_bytes-traffic.stores)
            self.assertEqual(operations[0].sparse.storage.slots, i+1)
            replay = rv64.replay_scheduled(breakdown.plan, corpus.cases[0].inputs)
            actual = breakdown.variant.outputs(replay.outputs)
            np.testing.assert_array_equal(actual["y"].array(), expected)
        self.assertTrue((args[4] == -321).all())

    def test_invalid_policy(self):
        options = gpu.Config(backend="sparse", num_warps=3, num_stages=2, producers=1)
        self.assertEqual(gpu.Config.parse(json.loads(json.dumps(options.describe()))), options)
        for settings in (dict(staging="direct", num_stages=2), dict(num_warps=1, producers=1),
                         dict(norm_order="tree")):
            with self.assertRaises(InvalidIR):
                gpu.Config(backend="sparse", **settings)
        with self.assertRaises(gpu.LanguageError):
            tl.dot_sparse(None, None, None)
