# SPDX-License-Identifier: Apache-2.0
"""Scalar coordinate reference on dense host state, independent of owner-local vector operations."""

import math

import numpy as np

import aigpu_ccl.sparse as sp
from managed_case import equal
from sparse_case import Sparse


def coordinate(method, row, col, gradient, fields, rate, decay, step):
    def get(name):
        arr = fields[name]
        return float(arr[row] if arr.ndim == 1 else arr[row, col])

    def store(name, value):
        fields[name][row, col] = value
        return get(name)

    w = get("master")
    if isinstance(method, sp.SGD):
        if not method.decoupled:
            gradient += decay * w
            decay = 0
        update = gradient
        if method.momentum:
            if step > 1:
                update = method.momentum * get("velocity") + gradient * (1 - method.dampening)
            update = store("velocity", update)
            if method.nesterov:
                update = gradient + method.momentum * update
    elif isinstance(method, sp.Lion):
        m = get("velocity")
        mixed = method.beta1 * m + (1 - method.beta1) * gradient
        update = int(mixed > 0) - int(mixed < 0)
        store("velocity", method.beta2 * m + (1 - method.beta2) * gradient)
    elif isinstance(method, sp.AdamW):
        m = store("first", method.beta1 * get("first") + (1 - method.beta1) * gradient)
        v = store("second", method.beta2 * get("second") + (1 - method.beta2) * gradient**2)
        if method.amsgrad:
            v = store("maximum", max(v, get("maximum")))
        update = (m / (1 - method.beta1**step)) / (
            math.sqrt(v / (1 - method.beta2**step)) + method.epsilon)
    elif isinstance(method, sp.FTRL):
        before = get("accumulator")
        n = store("accumulator", before + gradient**2)
        sigma = (math.sqrt(n) - math.sqrt(before)) / rate
        z = store("linear", get("linear") + gradient - sigma * w)
        if abs(z) <= method.l1:
            return 0.0
        return (math.copysign(method.l1, z) - z) / ((method.beta + math.sqrt(n)) / rate + method.l2)
    else:
        accum = get("accumulator")
        if not method.rowwise:
            accum = store("accumulator", accum + gradient**2)
        update = gradient / (math.sqrt(accum) + method.epsilon)
    return w - rate * (update + decay * w)


def reference(policy, fields, inputs, gradients, update):
    rows, width = fields["master"].shape
    dense = np.zeros((rows, width), dtype="f8")
    seen = set()
    for tokens, values in zip(inputs, gradients):
        for row, vec in zip(tokens, values):
            if row:
                dense[row] += vec
                seen.add(row)
    norm = math.sqrt(math.fsum(x*x for x in dense.flat))
    if policy.clip is not None and norm > policy.clip:
        dense *= policy.clip / norm
    rate = policy.learning_rate(update)
    for row in sorted(seen):
        step = int(fields["visits"][row]) + 1
        fields["visits"][row] = step
        fields["last"][row] = update
        if isinstance(policy.method, sp.AdaGrad) and policy.method.rowwise:
            fields["accumulator"][row] += sum(x*x for x in dense[row]) / width
        values = [coordinate(policy.method, row, col, dense[row, col], fields, rate,
                             policy.decay, step) for col in range(width)]
        length = math.sqrt(sum(x*x for x in values))
        if policy.max_norm and length > policy.max_norm:
            values = [v * policy.max_norm / length for v in values]
        fields["master"][row] = values
    return norm, len(seen), sum(x != 0 for batch in inputs for x in batch)


class Reference(Sparse):
    def run_rule(self, method, **options):
        current = self.begin(method, **options)
        fields = self.fields(current)
        reference_start = {k: v.copy() for k, v in fields.items()}
        initial = current
        rng = np.random.default_rng(617)
        groups = [
            ([1, 1, 0, 8], [2, 1], [6, 8]),
            ([4, 4], [], [5, 4, 0]),
            ([], [1, 1], [2, 3, 1, 7]),
            ([0, 7], [4, 8], [3, 0, 0, 7]),
            ([1, 6, 2], [3], []),
        ]
        for index, ids in enumerate(groups, start=1):
            forward = self.lookup(current, ids)
            gradients = []
            for item, queries in zip(forward, ids):
                expected = fields["master"][queries].copy()
                expected[np.asarray(queries, dtype="i8") == 0] = 0
                np.testing.assert_allclose(item.output, expected, rtol=2e-6, atol=1e-6)
                seed = rng.integers(-8, 8, size=item.output.shape).astype("f4") / 8
                gradients.append(seed)
            old = self.fields(current)
            result = self.step(current, forward, gradients)
            equal(old, self.fields(current))
            norm, rows, visits = reference(self.plan.policy, fields, ids, gradients, index)
            info = result[0].observation
            self.assertEqual((info.touched, info.occurrences), (rows, visits))
            self.assertAlmostEqual(info.norm, norm)
            self.assertEqual(info.after, index)
            self.assertTrue(info.applied)
            self.assertEqual(info.rate, self.plan.policy.learning_rate(index))
            actual = self.fields(result)
            for key in fields:
                if fields[key].dtype == np.uint64:
                    np.testing.assert_array_equal(actual[key], fields[key])
                else:
                    np.testing.assert_allclose(actual[key], fields[key], rtol=2e-6, atol=2e-7)
            np.testing.assert_array_equal(self.model(result), actual["master"])
            current = result
        equal(reference_start, self.fields(initial))

    def test_sgd_momentum(self):
        self.run_rule(sp.SGD(.5, dampening=.75), rate=.25, decay=.125, clip=.375)

    def test_nesterov(self):
        self.run_rule(sp.SGD(.75, nesterov=True, decoupled=True), rate=.5, decay=.25)

    def test_adam(self):
        self.run_rule(sp.AdamW(.5, .75, amsgrad=True), rate=.25, decay=.125,
                      max_norm=.375, schedule=sp.Schedule(2, 5, .25))

    def test_lion(self):
        self.run_rule(sp.Lion(.75, .25), rate=.125, decay=.125)

    def test_adagrad(self):
        self.run_rule(sp.AdaGrad(False, initial=.25), rate=.125, decay=.5)

    def test_row_adagrad(self):
        self.run_rule(sp.AdaGrad(True, initial=.5), rate=.125, clip=.25, max_norm=.5)

    def test_ftrl(self):
        self.run_rule(sp.FTRL(.5, .25, .75, .5), rate=.125, data=np.zeros((9, 3), "f4"))

    def test_exact_threshold(self):
        result = self.begin(sp.FTRL(l1=1), rate=1, data=np.zeros((9, 3), "f4"))
        ids = [[1], [], []]
        first = self.step(result, self.lookup(result, ids))
        np.testing.assert_array_equal(self.model(first), 0)
        second = self.step(first, self.lookup(first, ids))
        np.testing.assert_allclose(self.model(second)[1], -1 / (1 + math.sqrt(2)))
