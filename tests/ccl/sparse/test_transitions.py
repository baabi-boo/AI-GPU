# SPDX-License-Identifier: Apache-2.0
"""Reduced precision, multi-tape updates, veto recovery and sealed ownership."""

import copy
import importlib.util
import unittest

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.embedding as emb
import aigpu_ccl.managed as m
import aigpu_ccl.sparse as sp
import aigpu_drm.tensor as t
from managed_case import equal
from sparse_case import Sparse


class Transitions(Sparse):
    def test_multi_batch(self):
        initial = self.begin(sp.SGD(), rate=.5)
        lookup = self.lookup(initial, [[1, 0], [], [1, 4]], weights=[[2, 3], [], [-1, .5]])
        bags = self.lookup(initial, [[4, 4], [1, 3, 0], []], offsets=[[0, 2], [0, 3], [0]],
                           pool="mean")
        g1 = [np.full_like(item.output, 2) for item in lookup]
        g2 = [np.full_like(item.output, 4) for item in bags]
        expected = np.zeros_like(self.data)
        expected[1] = 2 * (2 - 1) + 4 / 2
        expected[4] = 2 * .5 + 4
        expected[3] = 4 / 2
        for mean in (True, False):
            outcome = self.many(initial, [(lookup, g1), (bags, g2)], average=mean)
            np.testing.assert_array_equal(self.model(outcome),
                                          self.data - .5 * expected / (2 if mean else 1))
            self.assertEqual(outcome[0].observation.batches, 2)
            self.assertEqual(outcome[0].observation.touched, 3)
            self.assertEqual(outcome[0].observation.occurrences, 7)
            for rank, ids in enumerate(([1, 0], [], [1, 4])):
                sample, unweighted = outcome[rank].sample_weights
                self.assertIsNone(unweighted)
                target = [0 if i == 0 else self.data[i].sum() * 2 for i in ids]
                np.testing.assert_array_equal(sample, target)
            np.testing.assert_array_equal(self.fields(outcome)["visits"], np.any(expected, axis=1))

    def test_repetition_and_frequency(self):
        result = self.begin(sp.SGD(), rate=.25)
        x = self.lookup(result, [[1, 1, 0], [1], [2]], frequency=True, average=True)
        y = self.step(result, x)
        expected = self.data.copy()
        expected[1:3] -= .25 / 3
        np.testing.assert_allclose(self.model(y), expected, atol=1e-7)
        self.assertEqual(y[0].observation.occurrences, 4)
        self.assertEqual(y[0].observation.touched, 2)

    def test_zero_gradient_still_active(self):
        result = self.begin(sp.SGD(), rate=.25, decay=.5)
        x = self.lookup(result, [[1, 1], [2], []], weights=[[1, -1], [0], []])
        y = self.step(result, x)
        expected = self.data.copy()
        expected[1:3] *= .875
        np.testing.assert_array_equal(self.model(y), expected)
        self.assertEqual(y[0].observation.norm, 0)
        self.assertEqual(y[0].observation.touched, 2)
        self.assertEqual(y[0].observation.factor, 1)

    def test_empty(self):
        result = self.begin(sp.AdamW(), rate=.25)
        x = self.lookup(result, [[0, 0], [], []])
        y = self.step(result, x, status="empty")
        self.assertEqual(y[0].state.identity, result[0].state.identity)
        for item in result:
            item.close()
        z = self.step(y, self.lookup(y, [[1], [], []]))
        self.assertEqual(z[0].observation.after, 1)

    def test_decoupled_full_decay(self):
        weights = np.full((9, 3), 2.0**80, dtype="f4")
        initial = self.begin(sp.SGD(decoupled=True), rate=1, decay=1, data=weights)
        outcome = self.step(initial, self.lookup(initial, [[1], [], []]))
        expected = weights.copy()
        expected[1] = -1
        np.testing.assert_array_equal(self.model(outcome), expected)

    def test_aggregate_clip(self):
        initial = self.begin(sp.SGD(), rate=1, clip=2.5)
        x = self.lookup(initial, [[1], [8], []])
        g = [np.zeros_like(item.output) for item in x]
        g[0][0, 0], g[1][0, 1] = 3, -4
        output = self.step(initial, x, g)
        self.assertEqual(output[0].observation.norm, 5)
        self.assertEqual(output[0].observation.factor, .5)
        expected = self.data.copy()
        expected[1, 0] -= 1.5
        expected[8, 1] += 2
        np.testing.assert_array_equal(self.model(output), expected)

    def test_precision_veto(self):
        table = emb.Table.balanced(5, 2, 2, dtype="f2")
        initial = self.begin(sp.SGD(), table=table, rate=1)
        x = self.lookup(initial, [[4], [2]])
        g = [np.full_like(x[0].output, 65536), np.ones_like(x[1].output)]
        skipped = self.step(initial, x, g, status="skipped")
        self.assertEqual(skipped[0].observation.failures, (sp.Failure(1, "weights"),))
        self.assertEqual(skipped[0].state.identity, initial[0].state.identity)
        equal(self.fields(initial), self.fields(skipped))
        updated = self.step(skipped, x)
        self.assertEqual(updated[0].state.updates, 1)
        expected = self.data.copy()
        expected[[2, 4]] -= 1
        np.testing.assert_array_equal(self.model(updated), expected)

    def test_accumulator_veto(self):
        initial = self.begin(sp.AdaGrad())
        x = self.lookup(initial, [[1], [8], []])
        g = [np.full_like(row.output, 1e30) for row in x]
        skipped = self.step(initial, x, g, status="skipped")
        self.assertEqual(skipped[0].observation.failures, (
            sp.Failure(0, "accumulator"), sp.Failure(2, "accumulator")))
        self.step(initial, x)

    def test_amsgrad_veto(self):
        initial = self.begin(sp.AdamW(0, 0, amsgrad=True))
        x = self.lookup(initial, [[5], [], []])
        g = [np.full_like(row.output, 1e30) for row in x]
        skipped = self.step(initial, x, g, status="skipped")
        self.assertEqual(skipped[0].observation.failures, (sp.Failure(0, "second"),))
        self.assertFalse(np.any(self.fields(skipped)["first"]))

    def test_master_veto(self):
        initial = self.begin(sp.SGD(), rate=1e6)
        x = self.lookup(initial, [[3], [], []])
        g = [np.full_like(row.output, 1e35) for row in x]
        skipped = self.step(initial, x, g, status="skipped")
        self.assertEqual(skipped[0].observation.failures, (sp.Failure(2, "master"),))

    def test_retain(self):
        result = self.begin()
        clone = self.own(copy.copy(result[0]))
        other = self.own(copy.copy(clone.state))
        model = self.own(other.model())
        result[0].close()
        fields = clone.state.inspect()
        fields["master"].fill(42)
        self.assertFalse(np.any(other.inspect()["master"] == 42))
        with self.assertRaises(ValueError):
            other.inspect(budget=m.Budget(arrays=1))
        other.close()
        clone.close()
        with self.assertRaises(RuntimeError):
            clone.state.inspect()
        with self.assertRaises(RuntimeError):
            clone.state.model()
        np.testing.assert_array_equal(model.arrays()["words"], self.data[4:])
        self.assertEqual(self.plan.storage(1).output_storage, 0)
        self.assertGreater(self.plan.storage(2).output_storage, 0)

    def narrow(self, scalar, dtype):
        table = emb.Table.split((1, 2), 2, dtype=scalar)
        data = np.array([[1, -1], [2, 4], [3, -2]], dtype="f4")
        raw = c.encode(data, dtype).view(scalar.bits)
        initial = self.begin(sp.SGD(), table=table, data=raw, bits=True, rate=2**-9)
        outcome = self.step(initial, self.lookup(initial, [[1], [2]]))
        master = data.copy()
        master[1:] -= 2**-9
        encoded = c.encode(master, dtype)
        np.testing.assert_array_equal(self.fields(outcome)["master"], master)
        np.testing.assert_array_equal(self.model(outcome, bits=True), encoded.view(scalar.bits))
        check = self.lookup(outcome, [[1, 2], []])
        np.testing.assert_array_equal(check[0].output, c.decode(encoded)[1:])

    def test_bfloat(self):
        self.narrow(t.Scalar.BF16, "u2")

    def test_fp16(self):
        self.narrow(t.Scalar.F16, "f2")

    @unittest.skipUnless(importlib.util.find_spec("ml_dtypes") is not None, "optional ml_dtypes")
    def test_fp8(self):
        import ml_dtypes

        self.narrow(t.Scalar.E4M3FN, ml_dtypes.float8_e4m3fn)
