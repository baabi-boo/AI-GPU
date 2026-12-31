# SPDX-License-Identifier: Apache-2.0
"""Scalar probability, finite-difference and cancellation controls for vocabulary shards."""

import math
import unittest

import numpy as np

import aigpu_ccl as ccl
from test_session import run_group


def oracle(logits, labels, k, smoothing):
    losses, truth, scores, probabilities, ids, partitions = [], [], [], [], [], []
    classes = logits.shape[-1]
    correct = 0
    for vector, label in zip(logits.reshape(-1, classes), labels.ravel(), strict=True):
        row = [float(x) for x in vector]
        chosen = sorted(range(classes), key=lambda i: (-row[i], i))[:k]
        scale = max(row)
        denominator = math.fsum(math.exp(x - scale) for x in row)
        normalizer = scale + math.log(denominator)
        ids.append(chosen)
        scores.append([row[i] for i in chosen])
        probabilities.append([row[i] - normalizer for i in chosen])
        partitions.append(normalizer)
        if label == -100:
            losses.append(0.)
            truth.append(0.)
        else:
            correct += int(label == chosen[0])
            truth.append(row[label] - normalizer)
            losses.append(math.fsum((normalizer - x) *
                                    ((1 - smoothing) * int(label == i) + smoothing / classes)
                                    for i, x in enumerate(row)))
    shape = (*labels.shape, k)
    return (np.asarray(losses).reshape(labels.shape), np.asarray(truth).reshape(labels.shape),
            np.asarray(scores).reshape(shape), np.asarray(probabilities).reshape(shape),
            np.asarray(ids).reshape(shape), np.asarray(partitions).reshape(labels.shape), correct)


def finite_difference(logits, labels, smooth):
    source = logits.astype(np.float64)
    gradient = np.empty_like(source)
    for location in np.ndindex(source.shape):
        saved = source[location]
        source[location] += 1.e-4
        plus = oracle(source, labels, 1, smooth)[0]
        source[location] = saved - 1.e-4
        minus = oracle(source, labels, 1, smooth)[0]
        gradient[location] = (plus - minus)[location[:-1]] / 2.e-4
        source[location] = saved
    return gradient


class Projection(unittest.TestCase):
    def test_probabilities(self):
        logits = np.random.default_rng(421).normal(0, 3, size=(2, 3, 11)).astype(np.float16)
        logits[0, 0, :] = -1
        logits[1, 0, [2, 3, 6, 8, 10]] = 33
        labels = np.array([[0, 3, 10], [2, -100, 1]], dtype=np.int64)
        widths = (2, 0, 4, 5)

        def run(session):
            with ccl.Group(session) as group:
                head = ccl.Vocabulary(group, widths, chunk_rows=4)
                self.assertEqual(head.classes, 11)
                self.assertEqual(head.lengths, widths)
                local = logits[..., head.start:head.stop].copy()
                predicted = head.top_k(local, 3)
                answer = head.cross_entropy(local, labels if group.rank == 2 else None,
                                             root=2, k=3, smoothing=.13, gradient=True,
                                             call=ccl.Call(tag=32))
                summary = answer.prediction
                np.testing.assert_array_equal(summary.ids, predicted.ids)
                np.testing.assert_array_equal(summary.scores, predicted.scores)
                np.testing.assert_array_equal(summary.log_probabilities, predicted.log_probabilities)
                self.assertEqual(summary.agreement.sequence, 7)
                self.assertEqual(answer.label_transfer.sequence, 8)
                self.assertEqual(summary.ready.sequence, 13)
                self.assertEqual(summary.ready.tag, 32)
                first, second = summary.chunks
                self.assertEqual((first.first, first.stop, second.first, second.stop), (0, 4, 4, 6))
                self.assertEqual(first.candidates.sequence, 9)
                self.assertEqual(second.statistics.sequence, 12)
                self.assertGreater(group.cache.hits, 0)
                return answer

        results = run_group(4, run)
        loss, truth, scores, logp, ids, partitions, correct = oracle(logits, labels, 3, .13)
        for answer in results:
            info = answer.prediction
            self.assertEqual(answer.active, 5)
            self.assertEqual(answer.correct, correct)
            self.assertEqual(answer.accuracy, correct / 5)
            self.assertAlmostEqual(answer.total, np.sum(loss))
            self.assertAlmostEqual(answer.mean, np.sum(loss) / 5)
            np.testing.assert_array_equal(info.ids, ids)
            np.testing.assert_array_equal(info.scores, scores)
            np.testing.assert_allclose(info.log_probabilities, logp, atol=1e-14)
            np.testing.assert_allclose(info.log_partition, partitions, atol=1e-14)
            np.testing.assert_allclose(answer.losses, loss, atol=1e-14)
            np.testing.assert_allclose(answer.target_log_probabilities, truth, atol=1e-14)
        expected = finite_difference(logits, labels, .13)
        gradients = np.concatenate([item.gradient for item in results], axis=-1)
        np.testing.assert_allclose(gradients, expected, atol=2.e-7)

    def test_winner_residual(self):
        def member(session):
            with ccl.Group(session) as group:
                head = ccl.Vocabulary(group, [1, 1])
                limit = np.finfo(np.float32).max
                x = [[0.], [limit]] if not group.rank else [[-40.], [-limit]]
                labels = np.array([0, 1], dtype="u8") if not group.rank else None
                return head.cross_entropy(np.array(x, dtype="f"), labels, gradient=True, k=2)

        a, b = run_group(2, member)
        epsilon = math.exp(-40.)
        self.assertEqual(a.losses[0], math.log1p(epsilon))
        self.assertEqual(a.gradient[0, 0], np.float32(-epsilon))
        self.assertEqual(b.gradient[0, 0], np.float32(epsilon))
        self.assertEqual(a.losses[1], 2 * float(np.finfo(np.float32).max))
        self.assertTrue(np.isfinite(b.prediction.log_probabilities).all())
        np.testing.assert_array_equal(b.prediction.ids, [[0, 1], [0, 1]])

    def test_single_class_and_empty(self):
        def member(session):
            with ccl.Group(session) as group:
                head = ccl.Vocabulary(group, [1, 0])
                for rows in (2, 0):
                    labels = np.full(rows, 3, dtype="i4") if group.rank == 1 else None
                    data = np.ones((rows, head.width), dtype="i1")
                    answer = head.cross_entropy(data, labels, root=1, ignore=3, smoothing=1)
                    self.assertEqual(answer.mean, 0.)
                    self.assertEqual(answer.accuracy, 0.)
                    self.assertIsNone(answer.gradient)
                    np.testing.assert_array_equal(answer.prediction.ids, np.zeros((rows, 1)))
                    np.testing.assert_array_equal(answer.losses, np.zeros(rows))
                    self.assertEqual(len(answer.prediction.chunks), int(rows > 0))

        run_group(2, member)

    def test_failure(self):
        def member(session):
            with ccl.Group(session) as group:
                member = group.rank
                widths = [2, 2] if mode != "layout" or member else [1, 3]
                head = ccl.Vocabulary(group, widths, **options)
                data = np.zeros((2, head.width), dtype=np.float32)
                ids = np.array([0, 4 if mode == "label" else 3], dtype="i4")
                if mode == "nonfinite" and not member:
                    data[0, 0] = np.nan
                with self.assertRaises((ValueError, TypeError, ccl.CollectiveError)):
                    head.cross_entropy(data, ids if not member or mode == "duplicate" else None,
                                       k=1 + int(mode == "k" and member == 1),
                                       smoothing=np.nan if mode == "smooth" else 0.)
                return session.progress.aborted

        for mode, options in (("layout", {}), ("label", {}), ("nonfinite", {}),
                              ("k", {}), ("smooth", {}), ("duplicate", {}),
                              ("chunk", dict(chunk_rows=1, chunk_limit=1)),
                              ("exchange", dict(exchange_bytes=8)),
                              ("results", dict(result_bytes=1))):
            with self.subTest(mode=mode):
                self.assertTrue(all(run_group(2, member)))

    def test_invalid_plan(self):
        with ccl.Session.local(1, 91)[0] as session, ccl.Group(session) as group:
            for widths in ([1, 2], [], [True], [0], [2**32]):
                with self.assertRaises((TypeError, ValueError)):
                    ccl.Vocabulary(group, widths)
            self.assertEqual(session.barrier().sequence, 1)
