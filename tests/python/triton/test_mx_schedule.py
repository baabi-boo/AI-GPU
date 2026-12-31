# SPDX-License-Identifier: Apache-2.0
"""JIT scaled products in the scalar and TFR tuning design spaces."""

import json
import unittest

import numpy as np

from aigpu_cc import InvalidIR, rv64
import aigpu_triton as gpu
from aigpu_triton import tuning as t
from test_microscale import operands, projection


def application(kind="mxfp4", *, seed=38):
    args, expected = operands(seed=seed, m=2, n=5, k=33, lhs=kind, rhs=kind)
    args[4].fill(-11)
    variants = (
        gpu.Config(num_warps=1, max_blocks=2),
        gpu.Config(num_warps=2, max_blocks=2, backend="mx", staging="both", num_stages=2, producers=1),
    )
    tuner = gpu.autotune(variants, ["M", "N", "K", "lhs_format"],
                          policy=t.Policy(t.Budget(builds=2, repetitions=1)))(projection)
    bound = tuner.bind(args[5], *args, kind, kind)
    case = t.Case.snapshot(bound.design, bound.arguments, expected={"y": expected})
    return bound, args, expected, t.Corpus(bound.design, [case])


class MatrixDeployment(unittest.TestCase):
    def test_exact_pipeline(self):
        for fmt in ("mxfp8", "mxbf8", "mxfp4", "nvfp4"):
            bound, args, expected, corpus = application(fmt)
            selection = t.select(bound.design)
            self.assertEqual(set(selection.selected), {0, 1})
            self.assertEqual(selection.forecast(0).matrix_stages, 0)
            self.assertEqual(selection.forecast(1).matrix_stages, 1)
            scaled = t.Breakdown.compute(bound.design, 1)
            matrix = next(stage for stage in scaled.plan.stages if stage.mx)
            cost = next(cost for cost in scaled.stages if cost.execution == "mx")
            self.assertEqual(cost.input_bytes, matrix.mx.cost.input_bytes)
            self.assertEqual(matrix.mx.grid.producers, 1)
            self.assertEqual(matrix.mx.storage.slots, 2)
            self.assertEqual(matrix.mx.instruction.format.value, fmt)
            bindings = dict(zip(("x", "weight", "factors", "residual"), args[:4], strict=True))
            uploaded = scaled.variant.inputs(bindings)
            physical = rv64.replay_mx(scaled.plan, uploaded)
            actual = scaled.variant.outputs(physical.outputs)
            np.testing.assert_array_equal(actual["y"].array(), expected)
            np.testing.assert_array_equal(args[4], np.full_like(expected, -11))
            self.assertEqual(len(corpus.cases), 1)

    def test_policy_roundtrip_and_rejections(self):
        policy = gpu.Config(num_warps=3, backend="mx", staging="left", producers=2, num_stages=2)
        self.assertEqual(gpu.Config.parse(json.loads(json.dumps(policy.describe()))), policy)
        for bad in ({"staging": "direct", "producers": 1}, {"layout": "linear"},
                    {"staging": "direct", "num_stages": 2}):
            with self.assertRaises(InvalidIR):
                gpu.Config(backend="mx", **bad)
        bound, _, _, _ = application("mxfp6_e2m3")
        with self.assertRaises(InvalidIR):
            t.Breakdown.compute(bound.design, 1)
