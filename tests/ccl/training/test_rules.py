# SPDX-License-Identifier: Apache-2.0
"""Optimizer planning, policy and counter boundaries."""

import unittest

import numpy as np

import aigpu_ccl.managed as m
import aigpu_ccl.training as tr


class Rules(unittest.TestCase):
    def setUp(self):
        self.model = m.Placement({"x": m.Field.balanced((2, 2), "f4", 3)})

    def test_types(self):
        for bad in (True, np.bool_(False), "0.125", None, complex(.25)):
            with self.assertRaises(TypeError):
                tr.Parameters(rate=bad)
        for bad in (0, np.inf, np.nan, -1, 1e-40, 1 << 1024):
            with self.assertRaises(ValueError):
                tr.Parameters(rate=bad)
        for wrong in ("bool", "u2", "f8", "c8", "i4"):
            model = m.Placement({"x": m.Field.owner((2,), wrong, 2)})
            with self.assertRaises(TypeError):
                tr.Optimizer(model)
        for bad in (tr.SGD(), True, object()):
            with self.assertRaises(TypeError):
                tr.Optimizer(self.model, bad)

    def test_bounds(self):
        cases = [
            lambda: tr.Parameters(None), lambda: tr.Parameters(schedule=[]),
            lambda: tr.Scale(3), lambda: tr.Scale(4, 8, 16), lambda: tr.Scale(4, 1, 4, 0),
            lambda: tr.Schedule(3, 3), lambda: tr.Schedule(floor=.5),
            lambda: tr.Schedule(end=7, floor=1.1), lambda: tr.Schedule(True),
            lambda: tr.AdamW(1), lambda: tr.AdamW(beta2=1.5), lambda: tr.AdamW(epsilon=0),
            lambda: tr.SGD(.25, dampening=.5, nesterov=True), lambda: tr.SGD(nesterov=True),
            lambda: tr.SGD(0, dampening=.5), lambda: tr.SGD(.2, nesterov=1),
            lambda: tr.LAMB(cap=0), lambda: tr.Lion(.5, -1), lambda: tr.AdamW(amsgrad=0),
            lambda: tr.Optimizer(self.model, {"y": tr.Parameters()}),
            lambda: tr.Optimizer(self.model, {"x": tr.SGD()}),
            lambda: tr.Optimizer(self.model, clip=0), lambda: tr.Optimizer(self.model, ema=1),
            lambda: tr.Optimizer(self.model, accumulation=0), lambda: tr.Optimizer(self.model, scale=1),
            lambda: tr.State(),
        ]
        for case in cases:
            with self.subTest(case=case), self.assertRaises((TypeError, ValueError)):
                case()

    def test_schedule(self):
        linear = tr.Schedule(3)
        self.assertEqual([linear.multiplier(i) for i in range(1, 6)], [1/3, 2/3, 1, 1, 1])
        cosine = tr.Schedule(2, 6, .25)
        self.assertEqual([cosine.multiplier(i) for i in (1, 2, 4, 6, 10)], [.5, 1, .625, .25, .25])
        with self.assertRaises(ValueError):
            cosine.multiplier(0)

    def test_snapshot(self):
        table = {"x": tr.Parameters(tr.Lion())}
        optimizer = tr.Optimizer(self.model, table)
        table.clear()
        self.assertEqual(optimizer.layout.parameters["x"].method, tr.Lion())
        with self.assertRaises(TypeError):
            optimizer.layout.parameters["x"] = tr.Parameters()
        with self.assertRaises(TypeError):
            optimizer.layout.slots["x"]["master"] = "other"
        self.assertEqual(optimizer.storage(2).slots_storage, 0)
        self.assertEqual(optimizer.gradient(2).logical_bytes, 16)

    def test_progress_invariants(self):
        scale = tr.Scale(4, 1, 8, 2)
        clock = tr.Clock.initial(scale)
        for i in range(100):
            clock = clock._next(scale, 3, i % 13 == 9)
            self.assertEqual(tr.Clock._decode(clock._encode(), scale, 3), clock)
        for bad in (tr.Clock(4, 2, 0, 0, 0, 8), tr.Clock(2, 0, 0, 0, 0, 4),
                    tr.Clock(3, 1, 0, 0, 1, 1), tr.Clock(1, 0, 1, 1, 0, 4),
                    tr.Clock(6, 2, 0, 0, 0, 3), tr.Clock(3, 0, 1, 0, 0, 8)):
            with self.assertRaises(ValueError):
                tr.Clock._decode(bad._encode(), scale, 3)
        with self.assertRaises(OverflowError):
            tr.Clock((1 << 64) - 1, 0, 0, 0, 0, 1)._next(scale, 1, False)

    def test_cosine_tail(self):
        schedule = tr.Schedule(end=1_000_000_001)
        self.assertAlmostEqual(schedule.multiplier(schedule.end - 1), 2.4674011002723395e-18,
                               delta=1e-32)
        self.assertEqual(schedule.multiplier(schedule.end), 0)
        self.assertEqual(schedule.multiplier(500_000_001), .5)

    def test_exact_growth_bounds(self):
        for interval in (1, 2, 3, 4):
            policy = tr.Scale(4, 1, 8, interval)
            # Enumerate all concrete schedules of up to eight attempts,
            # checking every candidate power-of-two scale at each state.
            states = {tr.Clock.initial(policy)}
            for attempts in range(9):
                for skips in range(attempts + 1):
                    updates = attempts - skips
                    for growth in range(interval):
                        for scale in (1, 2, 4, 8):
                            value = tr.Clock(attempts, updates, skips, 0, growth, scale)
                            if value in states:
                                value._check(policy, 1)
                            else:
                                with self.assertRaises(ValueError):
                                    value._check(policy, 1)
                states = {value._next(policy, 1, skip)
                          for value in states for skip in (False, True)}
