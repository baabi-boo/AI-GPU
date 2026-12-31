# SPDX-License-Identifier: Apache-2.0
"""Hard-negative sampled classification, query and table derivatives and a real owner step."""

import math

import numpy as np

import aigpu_ccl as c
from retrieval_case import Retrieval, filters, reference


class Loss(Retrieval):
    def train(self, current, queries, labels, blocked=None, **options):
        def worker(i):
            deny = filters(blocked[i]) if blocked is not None else None
            return self.index.train(self.groups[i], current[i].state, queries[i], labels[i],
                                    exclude=deny, call=c.Call(7), **options)
        output = self.run_ranks(worker)
        for rank, item in enumerate(output):
            self.assertEqual(item.tape.context, current[rank].state.identity)
            self.receipt(item.receipt, rank, 7)
            self.assertEqual(item.objective.mean, output[0].objective.mean)
        return output

    def update(self, current, results):
        return self.run_ranks(lambda i: self.optimizer.step(
            self.groups[i], current[i].state, *results[i].pair, self.leases[i]))

    def test_dense_reference(self):
        self.begin()
        initial = self.state()
        query = [np.array([[1, 2, 0], [3, 1, -1]], "f4"), np.empty((0, 3), "f4"),
                 np.array([[.5, -1, .125]], "f4")]
        targets = [np.array([1, 4]), np.array([], "i4"), np.array([3], "u8")]
        blocked = [[[1, 2], [1, 2, 3]], [], [[4, 4]]]
        gap, temperature = .125, .75
        actual = self.train(initial, query, targets, blocked, margin=gap, temperature=temperature)
        count = sum(map(len, targets))
        total = 0
        gradient = np.zeros_like(self.data, "f8")
        for i, item in enumerate(actual):
            for j, vector in enumerate(query[i]):
                target = int(targets[i][j])
                ignored = [*blocked[i][j], target]
                negatives, _ = reference(self.data, vector, self.index, ignored)
                ids = [target, *negatives]
                features = self.data[ids].astype("f8")
                logits = features @ vector
                logits[1:] += gap
                logits /= temperature
                probability = np.exp(logits - logits.max())
                probability /= probability.sum()
                loss = -math.log(probability[0])
                total += loss
                probability[0] -= 1
                coeff = probability / (temperature * count)
                dq = coeff @ features
                dw = coeff[:, None] * vector
                gradient[ids] += dw
                part = slice(item.offsets[j], item.offsets[j + 1])
                np.testing.assert_array_equal(item.rows[part], ids)
                self.assertAlmostEqual(item.objective.local[j], loss)
                np.testing.assert_allclose(item.objective.queries[j], dq, atol=1e-7)
                np.testing.assert_allclose(item.objective.rows[part], dw, atol=1e-7)
        self.assertAlmostEqual(actual[0].objective.mean, total / count)
        next_state = self.update(initial, actual)
        self.assertEqual(next_state[0].state.updates, 1)
        expected = self.data - .125 * gradient
        for i, item in enumerate(next_state):
            first, end = self.table.interval(i)
            if end > first:
                np.testing.assert_allclose(item.state.inspect()["master"], expected[first:end],
                                           rtol=1e-6, atol=1e-7)
        scores = self.run_ranks(lambda i: self.index.evaluate(
            self.groups[i], next_state[i].state, query[i]))
        for rank, item in enumerate(scores):
            self.assertEqual(item.context, next_state[rank].state.identity)

    def test_common_feature(self):
        data = np.array([[2**80, 1], [2**80, 0]], "f4")
        self.begin(data=data, lengths=(1, 1), k=1, padding=None)
        initial = self.state()
        inputs = [np.ones((1, 2), dtype="f4")] * 2
        actual = self.train(initial, inputs, [np.array([0])] * 2)
        p = 1 / (1 + math.e)
        self.assertAlmostEqual(actual[0].objective.mean, math.log1p(math.exp(-1)))
        np.testing.assert_allclose(actual[0].objective.queries[0], [0, -p/2], atol=1e-8)

    def test_weak_negative(self):
        data = np.array([[40.0], [0.0]], "f4")
        self.begin(data=data, lengths=(2,), k=1, padding=None)
        actual = self.train(self.state(), [np.ones((1, 1), "f4")], [np.array([0])])[0]
        self.assertGreater(actual.objective.mean, 0)
        self.assertLess(abs(actual.objective.mean / math.exp(-40) - 1), 1e-14)
        self.assertLess(actual.objective.rows[0, 0], 0)
        self.assertGreater(actual.objective.rows[1, 0], 0)

    def test_no_negatives(self):
        self.begin(data=np.ones((2, 1), "f4"), lengths=(1, 1), k=2)
        inputs = [np.ones((1, 1), "f4")] * 2
        results = self.train(self.state(), inputs, [np.array([1])] * 2)
        for item in results:
            self.assertEqual(item.objective.mean, 0)
            np.testing.assert_array_equal(item.matches.counts, 0)
            np.testing.assert_array_equal(item.objective.queries, 0)
            np.testing.assert_array_equal(item.objective.rows, 0)

    def test_no_inputs(self):
        self.begin()
        initial = self.state()
        inputs = [np.empty((0, 3), "f4")] * 3
        actual = self.train(initial, inputs, [np.empty((0,), "i8")] * 3)
        self.assertEqual(actual[0].objective.mean, 0)
        outcome = self.update(initial, actual)
        self.assertEqual(outcome[0].observation.status, "empty")
