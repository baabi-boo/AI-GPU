# SPDX-License-Identifier: Apache-2.0
"""Reduction order, row extraction, quantization drift and budget checks."""

import itertools
import json
import math
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import Builder, Tensor, norm, rv64
from aigpu_cc.ir import ArithmeticFault, InvalidIR
from test_norm import compile_rows, example


def bind(program, feeds):
    return tuple(feeds[n] for n in program.problem.operation.inputs)


class Precision(unittest.TestCase):
    def test_direct_example_keeps_singleton_prefixes(self):
        for output in ("float", "i8", "fixed", "dynamic"):
            with self.subTest(output=output):
                graph, feeds = example(shape=(1, 1, 3), axis=2, mode="rms_norm", residual=False,
                                       affine=0, output=output, fmt="mxfp6_e2m3")
                program = compile_rows(graph).stages[0].norm
                p, args = program.problem, bind(program, feeds)
                direct = norm.study(norm.Example(p, args, 0), feature=2)
                compact = norm.study(norm.isolate(p, args, 0), feature=2)
                self.assertEqual(direct.trials[0].result_sha256, norm.execute(p, args).digest())
                self.assertEqual(direct.trials[0].watched, compact.trials[0].watched)

    def test_lane_order(self):
        vector = [2**40, 1, -(2**40), 1, 0, 0, 0, 0, 1]
        total = norm.inspect_sum(vector, "ordered", 1)
        self.assertEqual(total.total, 2)
        self.assertEqual(total.lanes, ((2.0,),))
        tree = norm.inspect_sum(vector, "tree", 1)
        self.assertEqual(tree.total, 2)
        wider = norm.inspect_sum(vector, "tree", 2)
        self.assertEqual(wider.partials, (2., 1.))
        self.assertEqual(wider.total, 3.)
        self.assertEqual(wider.lanes[1], (1., 0., 0., 0., 0., 0., 0., 0.))
        self.assertEqual(norm.inspect_sum(vector, "wide", 1).total, math.fsum(vector))
        with self.assertRaises(InvalidIR):
            norm.inspect_sum([], "tree", 4)
        with self.assertRaises(InvalidIR):
            norm.inspect_sum(vector, "tree", 6)

    def test_row_isolation(self):
        for output, kind, residual in itertools.product(("float", "u8", "fixed", "dynamic"),
                                                           ("bf16", "fp16", "fp32"), (True, False)):
            with self.subTest(output=output, kind=kind, residual=residual):
                g, feeds = example(shape=(3, 2, 11), axis=1, output=output, fmt="mxfp6_e3m2",
                                   residual=residual, kind=kind, order="column")
                prog = compile_rows(g, algorithm="tree", warps=2).stages[0].norm
                p = prog.problem
                args = bind(prog, feeds)
                full = norm.normalize(p, args)
                with patch.object(Tensor, "array", side_effect=AssertionError("widened a whole operand")):
                    compact = norm.isolate(p, args, 1)
                actual = norm.normalize(compact.problem, compact.args)
                np.testing.assert_array_equal(full.array()[1], actual.array())
                full = norm.execute(p, args)
                local = norm.execute(compact.problem, compact.args)
                if output == "dynamic":
                    for before, after in zip(p.bundle.split(full), compact.problem.bundle.split(local)):
                        np.testing.assert_array_equal(before.array()[1], after.array())
                else:
                    np.testing.assert_array_equal(full.array()[1], local.array())
                study = norm.study(compact, feature=18)
                self.assertEqual(study.features, 22)
                self.assertEqual(study.trials[1].result_sha256, local.digest())
                self.assertEqual(study.trials[1].stats.row, 1)
                self.assertEqual(study.trials[1].watched["scheduled"], float(actual.array()[1, 7]))
                for trial in study.trials:
                    self.assertLessEqual(trial.changed_codes, 22)
                    self.assertLessEqual(trial.changed_scales, 2)
                json.dumps(study.describe(), allow_nan=False)

    def test_overflow_discrimination(self):
        b = Builder()
        x = b.input("x", (1, 8))
        graph = b.finish(b.op("rms_norm", x, epsilon=1e-5))
        values = Tensor.splat(graph.types[x], 2.0**100)
        program = compile_rows(graph, algorithm="tree").stages[0].norm
        compact = norm.isolate(program.problem, (values,), 0)
        study = norm.study(compact, feature=6)
        self.assertEqual(study.storage_floor.absolute, 0)
        for f32 in study.trials[:2]:
            self.assertTrue(math.isinf(f32.stats.variance))
            self.assertEqual(f32.reduction.absolute, 1)
            self.assertEqual(f32.changed_codes, 8)
        wide = study.trials[2]
        self.assertTrue(math.isfinite(wide.stats.variance))
        self.assertEqual(wide.changed_codes, 0)
        self.assertEqual(wide.watched["reconstructed"], 1.0)
        json.dumps(study.describe(), allow_nan=False)

    def test_precision_qualification(self):
        graph, _ = example(shape=(1, 9), output="dynamic", residual=False, affine=0, fmt="mxfp6_e3m2")
        program = compile_rows(graph).stages[0].norm
        values = np.array([[2**26, 1, -(2**26), 1, 0, 0, 0, 0, 1]], dtype=np.float32)
        compact = norm.isolate(program.problem, (Tensor.from_array(values),), 0)
        report = norm.study(compact, choices=(("ordered", 1), ("tree", 2), ("wide", 4)), feature=1)
        self.assertNotEqual(report.trials[0].stats.mean, report.trials[2].stats.mean)
        self.assertEqual(report.trials[2].changed_codes, 0)
        self.assertEqual(report.trials[2].watched["baseline_code"], report.trials[2].watched["scheduled_code"])
        self.assertEqual(report.trials[2].stats.baseline_mean, 3/9)
        self.assertEqual(report.trials[2].result_sha256, report.reference_sha256)

    def test_rejections(self):
        graph, feeds = example()
        program = compile_rows(graph).stages[0].norm
        p, args = program.problem, bind(program, feeds)
        with self.assertRaisesRegex(InvalidIR, "width limit"):
            norm.isolate(p, args, 1, max_width=30)
        with self.assertRaises(InvalidIR):
            norm.isolate(p, (), 0)
        with self.assertRaises(InvalidIR):
            norm.isolate(p, args, p.rows)
        compact = norm.isolate(p, args, 0)
        with self.assertRaises(InvalidIR):
            norm.study(compact, choices=(("wide", 1), ("wide", 1)))
        with self.assertRaises(InvalidIR):
            norm.study(compact, feature=-1)
        nan = Tensor.splat(args[0].type, np.inf)
        with self.assertRaisesRegex(ArithmeticFault, "finite"):
            norm.study(norm.isolate(p, (nan, *args[1:]), 0))


if __name__ == "__main__":
    unittest.main()
