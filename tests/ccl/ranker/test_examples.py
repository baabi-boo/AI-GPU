# SPDX-License-Identifier: Apache-2.0

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import unittest

import numpy as np

from aigpu_ccl import embedding as e, ranker as r, sparse as s


class Corpus(unittest.TestCase):
    def setUp(self):
        self.data = [[0, 2, 0, 4], [8, 7, 6, 5, 4, 3, 2], [8, 1, 2, 1, 1]]
        self.corpus = r.Sessions.from_sequences(self.data, 9, minimum=2, holdout=2)
        self.context = r.Context(width=3, decay=.5)

    def test_partition(self):
        c = self.corpus
        self.assertEqual((c.count, c.events, c.training, c.validation), (3, 16, 4, 6))
        self.assertEqual(c.nbytes, (16 + 4 + 3) * 4)
        batch = c.batch(np.array([3, 0, 2, 1, 1]), context=self.context)
        self.assertEqual(batch.positions.tolist(), [13, 6, 8, 7, 7])
        self.assertEqual(batch.sessions.tolist(), [2, 1, 1, 1, 1])
        self.assertEqual(batch.targets.tolist(), [2, 6, 4, 5, 5])
        self.assertEqual(batch.ids.tolist(), [8, 1, 8, 7, 7, 6, 5, 8, 7, 6, 8, 7, 6])
        self.assertFalse(batch.repeated.any())
        np.testing.assert_allclose(batch.history(3)[1], [1/7, 2/7, 4/7])
        self.assertEqual(batch.exclusions[0].tolist(), [0, 2, 4, 7, 10, 13])
        self.assertEqual(batch.nbytes, 8 * 6 + 8 * 13 + 5 * 24)
        for value in (batch.ids, batch.weights, batch.targets, batch.exclusions[0]):
            with self.assertRaises(ValueError):
                value.flags.writeable = True

    def test_strict_prefix(self):
        query = self.corpus.batch(np.arange(6), validation=True, context=self.context)
        self.assertEqual(query.positions.tolist(), [2, 3, 9, 10, 14, 15])
        self.assertEqual(query.repeated.tolist(), [1, 0, 0, 0, 1, 1])
        self.assertEqual(query.targets.tolist(), [0, 4, 3, 2, 1, 1])
        self.assertEqual(query.history(2)[0].tolist(), [6, 5, 4])
        self.assertEqual(query.history(3)[0].tolist(), [5, 4, 3])
        self.assertEqual(query.history(5)[0].tolist(), [1, 2, 1])
        with self.assertRaises(ValueError):
            query.history(6)
        empty = self.corpus.batch(np.empty(0, dtype="u4"), context=r.Context(exclude_seen=False))
        self.assertEqual(empty.offsets.tolist(), [0])
        self.assertEqual(empty.size, 0)
        self.assertIsNone(empty.exclusions)

    def test_all_ordinals_against_python(self):
        rng = np.random.default_rng(117)
        for width in range(3, 8):
            source = [rng.integers(0, 32, size=rng.integers(6, 18)).tolist() for _ in range(30)]
            corpus = r.Sessions.from_sequences((iter(session) for session in source), 32,
                                               holdout=3, minimum=3)
            for validation in (False, True):
                labels = []
                for index, session in enumerate(source):
                    end = len(session)
                    active = range(end - 3, end) if validation else range(3, end - 3)
                    for position in active:
                        prefix = session[max(position - width, 0):position]
                        labels.append((index, prefix, session[position]))
                order = rng.permutation(len(labels))
                batch = corpus.batch(order, validation=validation, context=r.Context(width, .875))
                for i, ordinal in enumerate(order):
                    session, prefix, target = labels[ordinal]
                    ids, weights = batch.history(i)
                    self.assertEqual(session, batch.sessions[i])
                    self.assertEqual(target, batch.targets[i])
                    self.assertEqual(target in prefix, bool(batch.repeated[i]))
                    self.assertEqual(prefix, ids.tolist())
                    values = [.875 ** j for j in reversed(range(len(prefix)))]
                    np.testing.assert_allclose(weights, np.divide(values, sum(values)), atol=1e-8)

    def test_storage_exact(self):
        first = self.corpus
        source = first.items.copy()
        starts = first.offsets.copy()
        other = r.Sessions(source, starts, 9, holdout=2, minimum=2, max_bytes=first.nbytes)
        generated = r.Sessions.from_sequences(self.data, 9, holdout=2, minimum=2,
                                              max_bytes=first.nbytes)
        source[:] = 2
        starts[:] = 0
        other.items.dtype = np.uint8
        np.testing.assert_equal(other.items, first.items)
        np.testing.assert_equal(other.offsets, first.offsets)
        self.assertEqual(first.fingerprint, other.fingerprint)
        self.assertEqual(first.fingerprint, generated.fingerprint)
        with self.assertRaises(ValueError):
            r.Sessions(first.items, first.offsets, 9, max_bytes=first.nbytes - 1)
        with self.assertRaises(ValueError):
            r.Sessions.from_sequences(self.data, 9, max_bytes=first.nbytes - 1)

    def test_bounds(self):
        for source in ([], [[1, 0]], [[], [1, 2, 3]], [[0, -1, 1]], [[0, 35, 2]],
                       [set(range(3))], [[0, 1, True]], [[1, 2.5, 4]], {"invalid": [1, 2, 3]}):
            with self.subTest(source=source), self.assertRaises((TypeError, ValueError)):
                r.Sessions.from_sequences(source, 9)
        for offsets in ([1, 3, 8], [0, 4, 7], [0, 2, 8, 7, 8], [0, 1, 8], [0]):
            with self.assertRaises(ValueError):
                r.Sessions(np.arange(8), np.asarray(offsets), 9)
        for options in (dict(max_bytes=96), dict(max_tokens=1), dict(context=r.Context(1)),
                        dict(validation=0)):
            with self.assertRaises((TypeError, ValueError)):
                self.corpus.batch(np.arange(2), **options)
        for array in (np.arange(6), np.array([[-1]]), np.ones(2), [0]):
            with self.assertRaises((TypeError, ValueError)):
                self.corpus.batch(array)
        with self.assertRaises(ValueError):
            self.corpus.batch(np.array([0]), max_bytes=192)

    def test_options(self):
        for bounds in (dict(width=0), dict(width=3, decay=1e-21), dict(decay=0),
                       dict(decay=np.inf), dict(decay=1.6), dict(exclude_seen=1)):
            with self.assertRaises((TypeError, ValueError)):
                r.Context(**bounds)
        for recipe in (dict(temperature=0), dict(temperature=1e-50), dict(margin=-1),
                       dict(negatives=0), dict(seed=True), dict(negatives=65537), dict(context=None)):
            with self.assertRaises((TypeError, ValueError)):
                r.Options(**recipe)
        with self.assertRaises(ValueError):
            r.Resources(explanations=-1)
        for table, rule, pad in (
            (e.Table.balanced(5, 2, 2), s.SGD(), None),
            (e.Table.balanced(9, 2, 2), s.FTRL(), None),
            (e.Table.balanced(9, 2, 2), s.AdaGrad(), 7),
        ):
            with self.assertRaises(ValueError):
                r.Trainer(s.Optimizer(table, s.Policy(rule), padding=pad), self.corpus)


class Schedule(unittest.TestCase):
    def test_full_coverage(self):
        for seed in (None, 0, (1 << 64) - 1):
            plan = r.Schedule(17, 4, seed)
            self.assertEqual(plan.batches, 5)
            self.assertEqual(plan.retained, 0 if seed is None else 68)
            previous = None
            for epoch in range(4):
                order = []
                for offset in range(5):
                    number = epoch * 5 + offset
                    ranks = (2, 1, 5, 4, 3)[offset]
                    self.assertEqual(plan.consumed(number), 17 * epoch + 4 * offset)
                    expected = plan.ordinals(number)
                    combined = []
                    for i in range(ranks):
                        window = plan.window(number, i, ranks)
                        actual = plan.ordinals(number, i, ranks)
                        self.assertEqual((window.epoch, window.ordinal), (epoch, offset))
                        self.assertEqual(window.local_size, len(actual))
                        self.assertEqual(window.size, len(expected))
                        np.testing.assert_equal(actual, expected[window.local])
                        combined.extend(actual.tolist())
                    self.assertEqual(combined, expected.tolist())
                    order.extend(combined)
                self.assertEqual(sorted(order), list(range(17)))
                if seed is None:
                    self.assertEqual(order, list(range(17)))
                elif previous is not None:
                    self.assertNotEqual(order, previous)
                previous = order

    def test_concurrent_epochs(self):
        plan = r.Schedule(37, 100, 351)
        fixed = plan.ordinals(2)
        fixed.dtype = "i1"
        indices = [0, 1, 0, 1, 2, (1 << 64) - 1] * 4
        with ThreadPoolExecutor(3) as pool:
            results = list(pool.map(plan.ordinals, indices))
        for update, order in zip(indices, results):
            np.testing.assert_equal(order, replace(plan).ordinals(update))
            self.assertFalse(order.flags.writeable)
            self.assertEqual(order.shape, (37,))
        self.assertNotEqual(plan.encode(), replace(plan, seed=0).encode())

    def test_invalid(self):
        for args in ((2, 0), (0, 1), (1, 2, False), (2, 2, 3, 63), (2, 1, -1)):
            with self.assertRaises((TypeError, ValueError)):
                r.Schedule(*args)
        for args in ((1, 1, 1), (2, -1, 3), (3, 0, 129), (4, 0, False), (1 << 64,)):
            with self.assertRaises((TypeError, ValueError)):
                r.Schedule(2, 1).window(*args)
