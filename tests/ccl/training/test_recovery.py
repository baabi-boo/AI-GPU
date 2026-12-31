# SPDX-License-Identifier: Apache-2.0
"""Numerical rejections stay synchronized. Storage and protocol faults abort the group."""

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_ccl.training as tr
import aigpu_drm as d
from managed_case import equal
from train_case import Train


def inputs(*values):
    return [{"weight": np.asarray(data, dtype=np.float32)} for data in values]


def common(value):
    return inputs([value, value], [value, value])


class Recovery(Train):
    def create(self, **options):
        return self.open({"weight": np.array([3, 5], "f2")}, size=2, **options)

    def test_reset_accumulation(self):
        policy = tr.Scale(8, 2, 32, interval=1)
        a = self.create(scale=policy, accumulation=3, groups=tr.Parameters(tr.SGD(), .25))
        b = self.step(a, common(4), status="accumulated")
        self.assertEqual(b[0].clock, tr.Clock(1, 0, 0, 1, 0, 8))
        np.testing.assert_array_equal(self.inspect(b)["weight"]["pending"], [.5, .5])
        bad = inputs([8, 1], [np.nan, 1])
        result = self.step(b, bad, status="skipped")
        self.assertEqual(result[0].clock, tr.Clock(2, 0, 1, 0, 0, 4))
        self.assertEqual(result[0].observation.failures, (tr.Failure(1, "weight", "input"),))
        self.assertNotIn("reduce_scatter", [s.kind for s in result[0].receipt.stages])
        equal(self.inspect(a)["weight"], self.inspect(result)["weight"])
        for value, status in ((4, "accumulated"), (12, "accumulated"), (8, "updated")):
            result = self.step(result, common(value), status=status)
        self.assertEqual(result[0].clock, tr.Clock(5, 1, 1, 0, 0, 8))
        equal(result[0].weights.arrays(), {"weight": np.array([2.5, 4.5], "f2")})
        np.testing.assert_array_equal(self.inspect(result)["weight"]["pending"], [0, 0])
        for _ in range(4):
            result = self.step(result, common(np.inf), status="skipped")
            self.assertEqual(len(result[1].observation.failures), 2)
        self.assertEqual(result[0].clock, tr.Clock(9, 1, 5, 0, 0, 2))
        self.assertFalse(any(item.progress.aborted for item in self.sessions))

    def test_moment_veto(self):
        start = self.create(groups=tr.Parameters(tr.AdamW(amsgrad=True)), ema=.5)
        good = self.step(start, common(1))
        bad = self.step(good, inputs([2, 1e24], [1, 1e24]), status="skipped")
        self.assertEqual(bad[0].observation.failures, (tr.Failure(1, "weight", "second"),))
        equal(self.inspect(good)["weight"], self.inspect(bad)["weight"])
        self.assertGreater(bad[0].observation.norm, 1e23)
        okay = self.step(bad, common(3))
        expected = self.step(good, common(3))
        equal(self.inspect(okay)["weight"], self.inspect(expected)["weight"])

    def test_model_veto(self):
        rule = tr.Parameters(tr.SGD(.5), rate=1, schedule=tr.Schedule(2))
        start = self.create(groups=rule, ema=.25)
        bad = self.step(start, inputs([2e5, 4], [2e5, 5]), status="skipped")
        self.assertEqual(bad[1].observation.failures, (tr.Failure(0, "weight", "weights"),))
        equal(self.inspect(bad)["weight"], self.inspect(start)["weight"])
        self.assertEqual(bad[1].clock.updates, 0)
        good = self.step(bad, common(2))
        self.assertEqual(good[0].observation.rates, (("weight", .5),))
        equal(good[0].weights.arrays(), {"weight": np.array([2, 4], "f2")})
        self.assertEqual(self.sessions[0].progress.aborted, False)

    def test_master_veto(self):
        start = self.create(groups=tr.Parameters(tr.SGD(), rate=2))
        failed = self.step(start, common(3e38), status="skipped")
        self.assertEqual(failed[0].observation.failures,
                         tuple(tr.Failure(i, "weight", "master") for i in range(2)))
        equal(failed[0].weights.arrays(), start[0].weights.arrays())

    def test_huge_gradients_clipped(self):
        start = self.create(groups=tr.Parameters(tr.SGD(), rate=.25), clip=4)
        okay = self.step(start, common(3e38))
        self.assertGreater(okay[0].observation.norm, float(np.finfo(np.float32).max))
        self.assertGreater(okay[0].observation.clip, 0)
        self.assertLess(okay[0].observation.clip, 1e-36)
        actual = self.inspect(okay)["weight"]["master"]
        np.testing.assert_allclose(actual, np.array([3, 5]) - 1 / np.sqrt(2), rtol=1e-6)

    def test_different_history(self):
        start = self.create(groups=tr.Parameters(tr.SGD(), rate=.1))
        left = self.step(start, common(.1))
        right = self.step(start, common(.2))
        self.assertEqual(left[0].clock, right[1].clock)
        self.assertNotEqual(left[0].state.identity, right[1].state.identity)
        self.reject(lambda i: self.plan.evaluate(self.groups[i], (left if i else right)[i].state,
                                                 self.leases[i]), (ValueError,))
        self.assertFalse(any(x.state.closed for x in left + right))

    def test_mismatched_owner(self):
        start = self.create()
        self.reject(lambda i: self.plan.evaluate(self.groups[i], start[1].state, self.leases[i]),
                    (ValueError,))

    def test_closed_state(self):
        start = self.create()
        start[1].state.close()
        self.reject(lambda i: self.plan.evaluate(self.groups[i], start[i].state, self.leases[i]),
                    (RuntimeError,))

    def test_unsupported_ema(self):
        start = self.create()
        self.reject(lambda i: self.plan.evaluate(self.groups[i], start[i].state,
                                                 self.leases[i], average=True), (ValueError,))

    def test_version_guard(self):
        start = self.create()
        gradients = [self.own(self.plan.gradient(i).upload(self.leases[i], values))
                     for i, values in enumerate(common(4))]
        versions = [g.versions() for g in gradients]
        with gradients[1].bundle() as bundle, bundle.at("weight") as field:
            field.write(field.read())
        self.reject(lambda i: self.plan.step(self.groups[i], start[i].state, gradients[i],
                                             self.leases[i], versions=versions[i]), (d.DriverError,))
        for output in start:
            equal(output.weights.arrays(), {"weight": np.array([3, 5], "f2")})

    def test_capacity_failure(self):
        start = self.create()
        closed = self.files[1].reserve()
        closed.close()
        self.reject(lambda i: self.plan.evaluate(self.groups[i], start[i].state,
                                                 closed if i else self.leases[i]),
                    (d.DriverError, RuntimeError))
        for board in self.boards:
            board.audit()
        equal(start[1].weights.arrays(), {"weight": np.array([3, 5], "f2")})

    def test_staging_limit(self):
        self.create()
        def run(i):
            amount = self.plan.storage(i).working - i
            return self.plan.initialize(self.groups[i], self.inputs[i], self.leases[i],
                                        budget=m.Budget(arrays=amount))
        self.reject(run, (ValueError,))

    def test_policy_mismatch(self):
        self.create()
        other = tr.Optimizer(self.plan.placement, tr.Parameters(rate=.02))
        self.reject(lambda i: (other if i else self.plan).initialize(
            self.groups[i], self.inputs[i], self.leases[i]), (ValueError,))

    def test_nonnumeric_model(self):
        self.start(2)
        placement = m.Placement({"weight": m.Field.balanced((2,), "f4", 2)})
        plan = tr.Optimizer(placement)
        inputs_ = self.distribute(placement, {"weight": np.array([np.nan, 1], dtype="f4")})
        problems = self.reject(lambda i: plan.initialize(self.groups[i], inputs_[i],
                                                         self.leases[i]), (c.CollectiveError,))
        self.assertEqual(problems[0].status, c.Status.NON_FINITE)
