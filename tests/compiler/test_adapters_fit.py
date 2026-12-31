# SPDX-License-Identifier: Apache-2.0
"""Compare low-rank extraction, global rank search and bank algebra with independent checks."""

from dataclasses import replace
from fractions import Fraction
import itertools
import math
import random
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, adapters as a
from test_adapters import dense, matrix, random_bank, spatial


def two_heads():
    b = Builder("pairs")
    x = b.input("x", (3, 3))
    base = Tensor.from_array(np.zeros((3, 3)), dtype="fp32")
    first = b.constant("first", base)
    second = b.input("second", base.type)
    dead = b.op("matmul", x, first)
    left = b.op("matmul", x, first)
    right = b.op("matmul", x, second)
    t = a.Target(first, 3, alpha=3., rank_stabilized=True)
    plan = a.Plan(b.finish(left, right), a.Recipe([replace(t, weight=second), t]), {second: base})
    tuned = {k: Tensor.from_array(np.diag(values), dtype="fp32")
             for k, values in ((first, [5., 4., 1.]), (second, [9., 8., 6.]))}
    return plan, tuned


class Ranks(unittest.TestCase):
    def test_exhaustive(self):
        rng = random.Random(843)
        for _ in range(100):
            curves = []
            for i in range(rng.randrange(1, 6)):
                n = rng.randrange(1, 5)
                scores = sorted((rng.randrange(10) for _ in range(n+1)), reverse=True)
                curves.append(a.Curve(f"p{i}", 2*rng.randint(1, 8), scores,
                                      rng.randrange(8), rng.randint(1, n)))
            cap = sum(c.minimum_bytes for c in curves)+rng.randrange(50)
            result = a.select(curves[::-1], cap)

            def possibilities():
                for ranks in itertools.product(*(range(c.minimum, c.maximum+1) for c in curves)):
                    cost = sum(c.bytes(r) for c, r in zip(curves, ranks, strict=True))
                    if cost <= cap:
                        error = sum(Fraction(c.residuals[r]) for c, r in zip(curves, ranks, strict=True))
                        yield float(error), cost, ranks

            self.assertEqual((result.residual_squared, result.parameter_bytes, tuple(result.ranks.values())),
                             min(possibilities()))
            self.assertLessEqual(result.describe()["residual_squared"], result.original_squared)

    def test_scale_separation(self):
        tail = a.select([a.Curve("x", 4, [1.e100, 2.**-1074])], 4).assignments[0]
        self.assertTrue(math.isclose(tail.relative_residual, 2.**-537/1.e50))
        self.assertGreater(tail.describe()["relative_residual"], 0.)
        curves = [a.Curve("a", 4, (1.e100, 1.e100)), a.Curve("b", 8, [1., 2.**-1074, 0.])]
        result = a.select(curves, 20)
        self.assertEqual(result.ranks, {"a": 1, "b": 2})
        self.assertEqual(result.assignments[1].relative_residual, 0.)
        self.assertEqual(result.parameter_bytes, 20)
        same = a.select([a.Curve("x", 4, [3., 2., 0.]), a.Curve("y", 4, [3., 2., 0.])], 12)
        self.assertEqual(same.ranks, {"x": 1, "y": 2})

    def test_limits(self):
        curves = [a.Curve(name, i+1, (10., 9., 5., 1.)) for i, name in enumerate("abcd")]
        for opts in (dict(max_frontier=1), dict(max_candidates=3), dict(max_candidates=16),
                     dict(max_live_entries=1), dict(max_rank_slots=5)):
            with self.subTest(opts=opts), self.assertRaises(InvalidIR):
                a.select(curves, 32, search=a.Search(**opts))
        with self.assertRaisesRegex(InvalidIR, "minimum ranks"):
            a.select(curves, 9)
        with self.assertRaises(InvalidIR):
            a.select(curves*2, 99)
        for invalid in ([], [-1., -2.], [2, 3], [True, 0.], [float("inf"), 0.]):
            with self.assertRaises(InvalidIR):
                a.Curve("head", 4, invalid)


class Extraction(unittest.TestCase):
    def test_global_allocation(self):
        plan, tuned = two_heads()
        result = a.fit(plan, tuned, byte_limit=96)
        self.assertEqual(result.selection.ranks, {"first": 1, "second": 3})
        self.assertEqual(result.selection.parameter_bytes, result.bank.plan.parameter_bytes)
        self.assertEqual(result.selection.residual_squared, 17.)
        self.assertAlmostEqual(result.weighted_residual_squared, 17.)
        self.assertEqual(result.maximum_absolute, 4.)
        self.assertEqual(result.reconstructions[0].coordinate, (1, 1))
        self.assertEqual(result.reconstructions[0].reconstructed, 0.)
        self.assertAlmostEqual(result.describe()["rmse"], math.sqrt(17./18))
        self.assertEqual(result.bank.plan.original, plan.original)
        complete = a.fit(plan, tuned)
        self.assertLess(complete.maximum_absolute, 2.e-6)
        self.assertIs(complete.bank.plan, plan)
        zero = a.fit(plan, plan.base, byte_limit=144)
        self.assertEqual(zero.selection.parameter_bytes, 48)
        self.assertEqual(zero.reconstructions[0].relative_error, 0.)
        self.assertEqual(zero.bank.merge_reference(), plan.original)

    def test_weighted_rank_fit(self):
        plan, tuned = two_heads()
        batch = {"x": Tensor.from_array(np.diag([0., .1, 8.]), dtype="fp32")}
        observed = a.calibrate(plan, [batch], floor=.01)
        self.assertEqual(observed.samples["first"], 3)
        self.assertEqual(observed.describe()["features"]["second"]["at_floor"], 1)
        fit = a.fit(plan, tuned, calibration=observed, byte_limit=48)
        self.assertEqual(fit.selection.ranks, {"first": 1, "second": 1})
        embedded = fit.bank.merge_reference()
        np.testing.assert_allclose(embedded.values["first"].value.array(), np.diag([0., 0., 1.]), atol=1.e-6)
        np.testing.assert_allclose(embedded.values["second"].value.array(), np.diag([0., 0., 6.]), atol=1.e-6)
        self.assertAlmostEqual(fit.weighted_residual_squared, fit.selection.residual_squared, places=6)
        self.assertLess(fit.selection.residual_squared, 1.)
        with self.assertRaisesRegex(InvalidIR, "another"):
            a.fit(fit.bank.plan, tuned, calibration=observed)
        with self.assertRaises(InvalidIR):
            a.fit(plan, tuned, calibration=replace(observed, weights={}))

    def test_canonical_direction(self):
        bank, data = dense(mode="dora", layout="column", transpose_b=False, transpose_a=True,
                           rank=3, floor=1.e-4)
        g = bank.plan.layers[0].geometry
        target = Tensor.from_array(np.arange(12).reshape(4, 3)/3, dtype="bf16")
        profile = a.calibrate(bank.plan, [data, data])
        reference = data["x"].array().astype(float)
        scale = np.sqrt(np.mean(reference**2, axis=(0, 2)))
        np.testing.assert_allclose(profile.weights[g.weight].array(), scale)
        result = a.fit(bank.plan, {g.weight: target}, calibration=profile)
        self.assertLess(result.maximum_absolute, 1.e-6)
        self.assertEqual(result.selection.parameter_bytes, 3*(4+3)*4+12)
        self.assertEqual(result.bank.plan.parameter_bytes, bank.plan.parameter_bytes)
        self.assertEqual(result.bank.merge_reference().types[g.weight], g.base)

    def test_spatial_tap_weights(self):
        bank, data = spatial()
        plan = bank.plan
        g = plan.layers[0].geometry
        values = data["x"].array().astype(float)
        padded = np.pad(values, ((0, 0), (0, 0), (1, 1), (2, 0)))
        patches = [padded[i, :, j*2:j*2+4:2, k:k+3].reshape(2, -1)
                   for i, j, k in itertools.product(range(2), range(2), range(6))]
        expected = np.sqrt(np.mean(np.square(patches), axis=0))
        observed = a.calibrate(plan, [data])
        self.assertEqual(observed.samples[g.weight], len(patches))
        np.testing.assert_allclose(observed.weights[g.weight].array(), expected)
        target = bank.merge_reference().values[g.weight].value
        fit = a.fit(plan, {g.weight: target}, calibration=observed)
        self.assertLess(fit.maximum_absolute, 1.e-6)
        self.assertLess(fit.selection.residual_squared, 1.e-12)

    def test_multisite_moments(self):
        b = Builder()
        x = b.input("x", (2, 2))
        w = b.constant("w", Tensor.from_array(np.diag([2., 3.]), dtype="fp32"))
        left = b.op("matmul", x, w)
        right = b.op("matmul", left, w, transpose_a=True)
        plan = a.Plan(b.finish(right), a.Recipe([a.Target(w, 1)]))
        values = Tensor.from_array([[1., 2.], [3., 4.]], dtype="fp32")
        profile = a.calibrate(plan, [{x: values}])
        self.assertEqual(profile.samples[w], 4)
        stacked = np.concatenate([values.array(), (values.array()@b.finish(right).values[w].value.array()).T])
        np.testing.assert_allclose(profile.weights[w].array(), np.sqrt((stacked**2).mean(axis=0)))

    def test_calibration_admission(self):
        bank, batch = spatial()
        for opts in (dict(max_batches=1), dict(max_work=2), dict(max_features=2),
                     dict(max_capture_bytes=1), dict(max_taps=1)):
            with self.subTest(opts=opts), self.assertRaises(InvalidIR):
                a.calibrate(bank.plan, [batch, batch], budget=a.CalibrationBudget(**opts))
        bad = {**batch, "x": Tensor.splat(bank.plan.arguments["x"], np.inf)}
        with self.assertRaises(InvalidIR):
            a.calibrate(bank.plan, [bad])
        with self.assertRaises(InvalidIR):
            a.calibrate(bank.plan, [batch], floor=0.)

    def test_preflight(self):
        plan, tuned = two_heads()
        with patch("numpy.linalg.svd", side_effect=AssertionError("SVD should not begin")):
            for opts in (dict(max_work=2), dict(max_order=2), dict(max_elements=9),
                         dict(max_factor_bytes=1), dict(max_groups=1)):
                with self.assertRaises(InvalidIR):
                    a.fit(plan, tuned, budget=a.FitBudget(**opts))
            with self.assertRaises(InvalidIR):
                a.fit(plan, tuned, byte_limit=47)
            with self.assertRaises(InvalidIR):
                a.fit(plan, {**tuned, "second": Tensor.splat(tuned["second"].type, np.nan)})
        with patch("numpy.linalg.svd", side_effect=np.linalg.LinAlgError()):
            with self.assertRaises(ArithmeticError):
                a.fit(plan, tuned)


class Composition(unittest.TestCase):
    def test_dense_and_grouped(self):
        for build in (dense, spatial):
            bank, _ = build()
            plan = bank.plan
            g = plan.layers[0].geometry
            target = replace(plan.recipe.targets[0], rank=1, alpha=2.)
            base = {} if g.constant else plan.base
            narrow = a.Plan(plan.source, a.Recipe([target]), base)
            other = random_bank(narrow, 1234)
            terms = [a.Term(bank, .75), a.Term(other, -.25)]
            old = g.canonical(plan.base[g.weight]).astype(float)
            expected = old+.75*(matrix(bank)-old)-.25*(matrix(other)-old)
            result = a.concatenate(terms, mode="materialized")
            self.assertEqual(result.plan.layers[0].target.rank, 3)
            np.testing.assert_allclose(matrix(result), expected, atol=1.e-7)
            blended = a.blend(terms)
            self.assertEqual(blended.describe()["terms"][1]["coefficient"], -.25)
            actual = blended.deploy().values[g.weight].value
            np.testing.assert_allclose(g.canonical(actual), expected, atol=1.e-7)

    def test_dora_and_cancellation(self):
        bank, _ = dense(mode="dora")
        terms = [a.Term(bank, 2.**100), a.Term(bank), a.Term(bank, -(2.**100))]
        self.assertEqual(a.blend(terms).deploy(), bank.merge_reference())
        with self.assertRaisesRegex(InvalidIR, "direction"):
            a.concatenate(terms)
        compressed = a.fit(bank.plan, a.blend(terms).weights)
        self.assertTrue(math.isfinite(compressed.rmse))

    def test_mixture_contract(self):
        bank, _ = dense()
        other, _ = dense(activation="silu")
        for fn in (a.concatenate, a.blend):
            with self.assertRaisesRegex(InvalidIR, "matching"):
                fn([a.Term(bank), a.Term(other)])
            for limits in (dict(max_input_bytes=1), dict(max_work=1)):
                with self.assertRaises(InvalidIR):
                    fn([a.Term(bank)], budget=a.CompositionBudget(**limits))
        with self.assertRaisesRegex(InvalidIR, "rank"):
            a.concatenate([a.Term(bank), a.Term(bank)])
        with self.assertRaises(InvalidIR):
            a.Term(bank, 0.)
