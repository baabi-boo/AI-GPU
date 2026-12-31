# SPDX-License-Identifier: Apache-2.0
"""Expert-bank movement, route modes and register tiling through the static DSL."""

from dataclasses import replace
import json
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, InvalidIR, moe, rv64
import aigpu_triton as gpu
import aigpu_triton.language as tl
from aigpu_triton import tuning


@gpu.jit
def routed(x, up, down, gate, logits, skip, result, H: tl.constexpr, O: tl.constexpr):
    row = tl.program_id(0)
    token = tl.load(x + row*5 + tl.arange(0, 5))
    score = tl.load(logits + row*3 + tl.arange(0, 3))
    idx = row*O + tl.arange(0, O)
    residual = tl.load(skip + idx)
    y = tl.expert_mlp(token, up, down, score, experts=3, hidden=H, outputs=O, k=2,
                      gate=gate, activation="relu", residual=residual)
    tl.store(result + idx, y)


@gpu.jit
def compact(x, up, down, mapping, ids, weights, result, MODE: tl.constexpr):
    row = tl.program_id(0)
    a = tl.load(x + row*6 + tl.arange(0, 6)).reshape(2, 3)
    ri = tl.load(ids + row*4 + tl.arange(0, 4)).reshape(2, 2)
    rw = tl.load(weights + row*4 + tl.arange(0, 4)).reshape(2, 2)
    if MODE == "unpaired":
        y = tl.expert_mlp(a, up, down, ri, experts=7, hidden=5, outputs=4, k=2,
                          router="external", weights=rw, mapping=mapping)
    elif MODE == "missing":
        y = tl.expert_mlp(a, up, down, ri, experts=7, hidden=5, outputs=4, k=2,
                          router="external")
    elif MODE == "changing":
        y = tl.expert_mlp(a, up+row, down, ri, experts=7, hidden=5, outputs=4, k=2,
                          router="external", weights=rw, mapping=mapping, resident=2)
    elif MODE == "shapes":
        y = tl.expert_mlp(a, up, down, ri, experts=7, hidden=5, outputs=4, k=2,
                          router="external", weights=rw.reshape(4), mapping=mapping, resident=2)
    else:
        y = tl.expert_mlp(a, up, down, ri, experts=7, hidden=5, outputs=4, k=2,
                          router="external", weights=rw, mapping=mapping, resident=2, activation="none")
    tl.store(result + row*8 + tl.arange(0, 8), y.reshape(8))


def inputs():
    rng = np.random.default_rng(56)

    def numbers(*dims):
        return (rng.integers(-4, 5, size=dims)/8).astype("f4")

    t, h, o = 3, 7, 17
    x = numbers(t, 5)
    up = numbers(3, 5, h)
    down = numbers(3, h, o)
    gate = numbers(*up.shape)
    scores = np.array([[1, 1, 1], [2, 3, 3], [4, 1, 4]], "f4")
    skip = numbers(t, o)
    result = np.full_like(skip, -1000.)
    selected = np.argsort(-scores, axis=1, kind="stable")[:, :2]
    y = np.zeros_like(skip)
    for token, row in enumerate(selected):
        for idx in row:
            hidden = (x[token] @ up[idx])*np.maximum(0., x[token] @ gate[idx])
            y[token] += .5*(hidden @ down[idx])
    return (x, up, down, gate, scores, skip, result, h, o), y+skip


def compressed():
    x = np.arange(12, dtype="f4").reshape(4, 3)
    up = np.arange(30, dtype="f4").reshape(2, 3, 5)/8
    down = np.arange(40, dtype="f4").reshape(2, 5, 4)/16
    table = np.array([-1, 1, -1, -1, 0, -1, -1], "i4")
    ids = np.array([[1, 4], [1, 1], [4, 4], [4, 1]], "i4")
    weights = np.array([[.5, -.25], [.75, 1.], [0., 1.], [.625, -.5]], "f4")
    output = np.full((4, 4), -1, "f4")
    expected = np.zeros_like(output)
    for row, features in enumerate(x):
        for i, choice in enumerate(ids[row]):
            expert = table[choice]
            expected[row] += (features @ up[expert] @ down[expert])*weights[row, i]
    return (x, up, down, table, ids, weights, output, "run"), expected


def application():
    args, expected = inputs()
    variants = (
        gpu.Config(backend="moe", num_warps=1, hidden_tile=4, expert_columns=1, cache_tokens=False),
        gpu.Config(backend="moe", num_warps=2, hidden_tile=7, expert_columns=2, cache_tokens=True),
    )
    policy = tuning.Policy(tuning.Budget(builds=2, repetitions=1))
    tuner = gpu.autotune(variants, key=["H", "O"], policy=policy)(routed)
    app = tuner.bind(3, *args)
    case = tuning.Case.snapshot(app.design, app.arguments, expected={"result": expected})
    return app, args, expected, tuning.Corpus(app.design, [case])


class Kernel(unittest.TestCase):
    def test_independent_reference(self):
        args, expected = inputs()
        routed[3](*args, launch=gpu.Reference(writeback=True))
        np.testing.assert_array_equal(args[6], expected)

    def test_compacted(self):
        args, expected = compressed()
        compact[2](*args, launch=gpu.Reference(writeback=True))
        np.testing.assert_array_equal(args[6], expected)
        args[4][2, 0] = 3
        with self.assertRaisesRegex(ArithmeticFault, "not resident"):
            compact[2](*args, launch=gpu.Reference(writeback=True))
        np.testing.assert_array_equal(args[6], expected)

    def test_rejections(self):
        args, _ = compressed()
        for mode in ("unpaired", "missing", "changing", "shapes"):
            with self.subTest(mode=mode), self.assertRaises(gpu.Diagnostic):
                compact.compile(2, *args[:-1], mode)
        with self.assertRaises(gpu.Diagnostic):
            compact.compile(2, args[0], args[1], args[2].reshape(-1)[:-2], *args[3:])

    def test_configurations(self):
        base = gpu.Config(backend="moe", hidden_tile=8)
        cases = tuning.expand(base=base, expert_columns=(1, 2, 3), cache_tokens=(True, False))
        self.assertEqual(len(cases), 6)
        for delta in (dict(num_stages=2), dict(traversal="column"), dict(backend="wmma"),
                      dict(hidden_tile=0), dict(cache_tokens=1), dict(expert_columns=False)):
            with self.assertRaises(InvalidIR):
                replace(base, **delta)

    def test_measured_cases(self):
        app, args, expected, corpus = application()
        prepared = tuning.prepare(corpus)
        self.assertEqual(set(prepared.selection.selected), {0, 1})
        for index, config in enumerate(app.design.space.configs):
            self.assertEqual(gpu.Config.parse(json.loads(json.dumps(config.describe()))), config)
            report = tuning.Breakdown.compute(app.design, index)
            job = next(s.moe for s in report.plan.stages if s.moe)
            self.assertIsInstance(job, moe.Program)
            self.assertTrue(job.problem.gated and job.problem.residual)
            cost = next(c for c in report.stages if c.execution == "moe")
            traffic = job.cost.traffic
            self.assertEqual(cost.input_bytes, traffic.global_bytes-traffic.stores)
            observed = rv64.replay_scheduled(report.plan, corpus.cases[0].inputs)
            output = report.variant.outputs(observed.outputs)["result"].array()
            np.testing.assert_array_equal(output, expected)


if __name__ == "__main__":
    unittest.main()
