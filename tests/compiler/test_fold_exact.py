# SPDX-License-Identifier: Apache-2.0
"""Independent rational arithmetic and precision-constrained fold selection."""

from dataclasses import replace
from fractions import Fraction
import json
from unittest.mock import patch
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, Builder, fold, InvalidIR, rv64, Tensor
from aigpu_cc.passes import CapacityError
from test_fold import graph, program, values


def rational(data, kind, correction):
    xs = [Fraction(float(x)) for x in data.ravel()]
    total = sum(xs)
    if kind == "sum":
        return total
    mean = total/len(xs)
    if kind == "mean":
        return mean
    return sum((value-mean)**2 for value in xs)/(len(xs)-correction)


class Reference(unittest.TestCase):
    def test_against_fraction(self):
        rng = np.random.default_rng(1271)
        for kind in ("sum", "mean", "variance"):
            correction = {"correction": 4} if kind == "variance" else {}
            for dtype in ("fp16", "bf16", "fp32"):
                source = graph(kind, dtype, (3, 4, 11), layout="column", axes=(2, 0),
                               keepdims=True, **correction)
                operand = values(source, rng.normal(size=(3, 4, 11)))
                p = program(source).problem
                truth = fold.correctly_rounded(p, operand)
                self.assertEqual(truth.output.type.shape, (1, 4, 1))
                words = np.frombuffer(truth.output.data, dtype="<u4")
                for i in range(4):
                    result = fold.exact_row(p, operand, i)
                    baseline = rational(operand.array()[:, i], kind, p.adjustment)
                    self.assertEqual(Fraction(result.numerator, result.denominator), baseline)
                    self.assertEqual(result.index, (0, i, 0))
                    self.assertEqual(result.word, int(words[i]))
                    # Independent nearest and both neighbors, including parity on ties.
                    candidate = np.float32(float(baseline))
                    choices = [candidate, *(np.nextafter(candidate, target)
                                             for target in (np.float32(np.inf), np.float32(-np.inf)))]
                    best = min(choices, key=lambda x: (
                        abs(Fraction(float(x))-baseline), int(x.view("<u4")) % 2))
                    self.assertEqual(int(best.view("<u4")), result.word)

    def test_rounding_boundaries(self):
        step = 2.**-149
        for pair, expected in (
            ((0., step), 0), ((0., -step), 1 << 31), ((step, 2*step), 2),
            ((2*step, 3*step), 2), ((2.**-126-step, 2.**-126), 1 << 23),
            ((1., 1.+2.**-23), 0x3f800000), ((2.-2.**-23, 2.), 0x40000000),
        ):
            source = graph("mean", shape=(2,))
            result = fold.exact_row(program(source).problem, values(source, pair), 0)
            self.assertEqual(result.word, expected)
        source = graph("sum", shape=(2,))
        p = program(source).problem
        huge = float(np.finfo(np.float32).max)
        for extra, expected in ((2.**102, 0x7f7fffff), (2.**103, 0x7f800000), (huge, 0x7f800000)):
            result = fold.exact_row(p, values(source, (huge, extra)), 0)
            self.assertEqual(result.word, expected)

    def test_catastrophic_cancellation(self):
        source = graph(shape=(4, 4))
        operand = values(source, [[2.**100, 1, -2.**100, 0], [0, 0, 0, 0],
                                  [-2, 2, 0, 0], [2.**100, 2.**-149, 0, -2.**100]])
        p = program(source).problem
        truth = fold.correctly_rounded(p, operand)
        self.assertEqual(truth.zero_sums, 2)
        self.assertEqual(truth.exact_cancellations, 1)
        self.assertEqual(truth.first_exact, 2)
        self.assertEqual(truth.worst_finite, 3)
        self.assertEqual(truth.lost_bits, 250)
        self.assertEqual(truth.output.array().tolist(), [1., 0., 0., 2.**-149])
        self.assertIsNone(fold.exact_row(p, operand, 2).cancellation)
        self.assertEqual(fold.exact_row(p, operand, 1).cancellation, 0)
        self.assertEqual(truth.describe()["output_sha256"], truth.output.digest())

    def test_singular_and_capacity(self):
        source = graph(shape=(2, 2))
        p = program(source).problem
        bad = values(source, [[1, 0], [np.inf, np.nan]])
        self.assertRaises(ArithmeticFault, fold.correctly_rounded, p, bad)
        self.assertRaises(ArithmeticFault, fold.exact_row, p, bad, 1)
        self.assertEqual(fold.exact_row(p, bad, 0).word, 0x3f800000)
        self.assertRaises(InvalidIR, fold.correctly_rounded, p, bad, max_elements=3)
        self.assertRaises(InvalidIR, fold.exact_row, p, bad, 0, max_elements=1)
        self.assertRaises(InvalidIR, fold.exact_row, p, bad, 2)
        nonfloat = graph("sum", "i32", (1,))
        self.assertRaises(InvalidIR, fold.correctly_rounded, program(nonfloat).problem, values(nonfloat, [1]))


class Calibration(unittest.TestCase):
    def test_scheduled_intermediate_operands(self):
        b = Builder()
        x = b.input("x", (2, 4))
        y = b.op("sum", x, axes=(1,), name="first")
        z = b.op("mean", y, axes=(0,), name="second")
        arg = b.op("argmax", y, axis=0)
        g = b.finish(z, arg)
        operand = values(g, [[2.**30, 1, -2.**30, 1], [1, 1, 1, 1]])
        options = rv64.Options(fold=fold.Policy(chunk=4))
        selected = rv64.lower(g, options)
        audit = rv64.assess_folds(selected, {x: operand})
        self.assertFalse(audit.passed)
        self.assertEqual(audit.failures, 1)
        self.assertEqual(len(audit.schedule.reductions), 3)
        first, second = audit.checked
        self.assertEqual(first.first_failure.word, 0x40000000)
        self.assertEqual(first.accuracy.observed_sha256, second.input_sha256)
        self.assertTrue(second.accuracy.passed)
        self.assertEqual(audit.schedule.outputs[z].array(), 2.5)
        self.assertEqual(audit.elements, 10)
        self.assertRaisesRegex(InvalidIR, "first: row 0", audit.require)
        self.assertRaises(CapacityError, rv64.assess_folds, selected, {x: operand}, max_work=audit.work-1)
        self.assertRaises(CapacityError, rv64.assess_folds, selected, {x: operand}, max_elements=9)
        self.assertRaises(InvalidIR, rv64.assess_folds, rv64.lower(g), {x: operand})
        selected = rv64.lower(g, replace(options, fold=fold.Policy(chunk=4, wide=True)))
        audit = rv64.assess_folds(selected, {x: operand})
        self.assertTrue(audit.passed)
        self.assertEqual(audit.require().outputs[z].array(), 3.)

    def test_reference_gate(self):
        source = graph("sum", shape=(5, 2))
        large = float(np.finfo(np.float32).max)
        data = values(source, [[-0., 0.], [large, large], [-large, -large], [1, 0], [0, 0]])
        p = program(source).problem
        exact = fold.correctly_rounded(p, data)
        self.assertEqual(exact.infinities, 2)
        opposite = Tensor.from_array([-0., np.inf, np.inf, 1+2.**-23, np.nan], p.output)
        result = fold.compare(p, exact, opposite, fold.Targets())
        self.assertEqual(result.max_ulps, 1)
        self.assertEqual(result.first_failure.row, 1)
        self.assertEqual(result.worst_finite.row, 3)
        self.assertEqual(result.opposite_zeros, 1)
        self.assertEqual(result.nonfinite, 3)
        self.assertEqual(result.nans, 1)
        self.assertEqual(result.mismatched_infinities, 1)
        self.assertEqual(result.failures, 4)
        relaxed = fold.compare(p, exact, opposite, fold.Targets(1, finite=False))
        self.assertEqual(relaxed.failures, 2)
        self.assertEqual(relaxed.first_failure.reason, "infinity mismatch")
        self.assertIsNone(relaxed.first_failure.ulps)
        strict = fold.compare(p, exact, opposite, fold.Targets(1, signed_zero=True, finite=False))
        self.assertEqual(strict.first_failure.reason, "zero sign")
        self.assertEqual(strict.failures, 3)
        self.assertTrue(fold.compare(p, exact, exact.output, fold.Targets(finite=False)).passed)

    def test_multichunk(self):
        source = graph("sum", shape=(33000, 1))
        p = program(source).problem
        left = Tensor.splat(p.output, 0.)
        truth = fold.Rounded(left, p.rows, 0, None, None, 0, 0)
        right = np.zeros(p.output.shape, dtype="f4")
        right[0] = 2.**-149
        right[-1] = -3*2.**-149
        result = fold.compare(p, truth, Tensor.from_array(right, p.output), fold.Targets(1))
        self.assertEqual(result.first_failure.row, p.rows-1)
        self.assertEqual(result.worst_finite.row, p.rows-1)
        self.assertEqual(result.max_ulps, 3)
        self.assertEqual(result.total_ulps, 4)

    def test_select_over_multiple_inputs(self):
        source = graph("sum", shape=(4,))
        prog = program(source, warps=None)
        ordinary = values(source, [1, 2, 3, 4])
        ill = values(source, [2.**30, 1, -2.**30, 1])
        study = fold.calibrate(prog, (ordinary, ill), sampling=fold.Sampling(chunks=(4,)))
        self.assertTrue(study.passed)
        self.assertTrue(study.require().wide)
        self.assertEqual(study.inputs, (ordinary.digest(), ill.digest()))
        self.assertTrue(all(t.failures == int(not t.program.wide) for t in study.trials))
        self.assertEqual(study.require().grid.chunk, 4)
        self.assertEqual(study.require().grid.warps, 1)
        self.assertEqual(study.require().problem, prog.problem)
        self.assertEqual(len(json.loads(json.dumps(study.describe()))["trials"]), 6)
        self.assertEqual(fold.replay(study.require(), ill).output, study.baselines[1].output)

    def test_no_passing_choice(self):
        source = graph(shape=(4,))
        ill = values(source, [2.**100, 1, -2.**100, 1])
        study = fold.calibrate(program(source), (ill,), sampling=fold.Sampling(chunks=(4,)))
        self.assertFalse(study.passed)
        self.assertIsNone(study.selected)
        self.assertRaises(InvalidIR, study.require)
        self.assertTrue(all(not t.results[0].passed for t in study.trials))
        self.assertTrue(all(t.results[0].first_failure.reason == "distance" for t in study.trials))

    def test_filter_and_charge(self):
        source = graph(shape=(5, 33))
        operand = Tensor.splat(source.types["x"], 1.)
        prog = program(source, warps=None)
        options = fold.Sampling(chunks=(4, 8))
        full = fold.calibrate(prog, (operand,), sampling=options)
        reported = full.describe()
        self.assertTrue(reported["passed"])
        self.assertEqual(len(full.trials), 12)
        threshold = min(t.program.cost.work for t in full.trials)
        part = fold.calibrate(prog, (operand,), sampling=options, max_device_work=threshold)
        self.assertTrue(part.skipped)
        self.assertTrue(part.passed)
        self.assertTrue(all(t.program.cost.work == threshold for t in part.trials))
        with patch("aigpu_cc.fold.calibrate.correctly_rounded", side_effect=AssertionError("late admission")):
            self.assertRaises(CapacityError, fold.calibrate, prog, (operand,),
                              sampling=replace(options, max_work=full.work-1))
            self.assertRaises(CapacityError, fold.calibrate, prog, (operand, operand),
                              sampling=replace(options, max_elements=operand.type.numel))
            self.assertRaises(CapacityError, fold.calibrate, prog, (operand,), max_device_work=threshold-1)
        self.assertRaises(InvalidIR, fold.calibrate, prog, ())
        self.assertRaises(InvalidIR, fold.Sampling, chunks=(2, 2))
        self.assertRaises(InvalidIR, fold.Sampling, precision="fp16")
        self.assertRaises(InvalidIR, fold.Targets, finite=1)


if __name__ == "__main__":
    unittest.main()
