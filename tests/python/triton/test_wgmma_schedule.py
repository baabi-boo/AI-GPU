# SPDX-License-Identifier: Apache-2.0
"""WGMMA schedule selection, replay and bounds for a real block-pointer program."""

from dataclasses import replace
import json
import unittest

import numpy as np

import aigpu_triton as gpu
from aigpu_triton import tuning
from aigpu_cc import InvalidIR, rv64
from aigpu_cc.passes import CapacityError
from test_examples import grid, matmul, product


def application(kind="i1"):
    args, expected = product(m=11, n=9, k=19, kind=kind)
    args[3].fill(-1)
    settings = (
        gpu.Config(num_warps=2, backend="wmma", staging="direct"),
        gpu.Config(num_warps=3, backend="wgmma", acc_registers=8, num_stages=3,
                   a_source="block", b_layout="linear", producers=1),
        gpu.Config(num_warps=2, backend="wgmma", acc_registers=16, num_stages=4,
                   a_source="register", b_layout="block", producers=1, fixed_fprs=20),
    )
    tune = gpu.autotune(settings, key=["M", "N", "K"],
                        policy=tuning.Policy(tuning.Budget(builds=3, repetitions=1)))(matmul)
    bound = tune.bind(grid, *args)
    case = tuning.Case.snapshot(bound.design, bound.arguments, expected={"result": expected})
    return bound, args, expected, tuning.Corpus(bound.design, [case])


class WarpGroupDeployment(unittest.TestCase):
    def test_three_schedules(self):
        for kind in ("i1", "f2"):
            bound, args, expected, corpus = application(kind)
            checked = tuning.prepare(corpus)
            self.assertEqual(set(checked.selection.selected), {0, 1, 2})
            self.assertEqual(len(checked.comparisons), 3)
            for index in (1, 2):
                details = tuning.Breakdown.compute(bound.design, index)
                policies = details.plan.options
                self.assertEqual(policies.wgmma.accumulators, 8*index)
                groups = [s.wgmma for s in details.plan.stages if s.wgmma]
                self.assertEqual(len(groups), 2)
                self.assertEqual(checked.selection.forecast(index).matrix_stages, len(groups))
                self.assertEqual(checked.selection.forecast(index).dxa_issues, 4)
                counts = (s for s in details.stages if s.execution == "wgmma")
                for cost, p in zip(counts, groups, strict=True):
                    self.assertEqual(cost.input_bytes, p.cost.input_bytes+p.cost.bias_bytes)
                    self.assertEqual(p.instruction.register_left, index == 2)
                    self.assertEqual(p.storage.slots, 2+index)
                simulation = rv64.replay_tfr(details.plan, corpus.cases[0].inputs)
                value = details.variant.outputs(simulation.outputs)["result"]
                np.testing.assert_array_equal(value.array(), expected)
                np.testing.assert_array_equal(args[3], np.full_like(expected, -1))

    def test_schedule_axes(self):
        base = gpu.Config(backend="wgmma", num_warps=3, producers=1, num_stages=4)
        settings = tuning.expand(base=base, acc_registers=(8, 16), a_source=("block", "register"),
                                 b_layout=("block", "linear"))
        self.assertEqual(len(settings), 8)
        for candidate in settings:
            record = json.loads(json.dumps(candidate.describe()))
            self.assertEqual(gpu.Config.parse(record), candidate)
        for invalid in (dict(staging="both"), dict(b_layout="register"), dict(num_stages=5),
                        dict(acc_registers=32, a_source="register"), dict(fixed_fprs=33)):
            with self.assertRaises(InvalidIR):
                replace(base, **invalid)
        for mode in ("mx", "wmma", "shared", "scalar"):
            with self.assertRaises(InvalidIR):
                gpu.Config(backend=mode, b_layout="linear")
        args, _ = product()
        unplaceable = gpu.autotune([replace(base, fixed_fprs=7)])(matmul)
        with self.assertRaisesRegex(CapacityError, "fixed register budget"):
            unplaceable.plan(grid, *args).check()
