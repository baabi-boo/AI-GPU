# SPDX-License-Identifier: Apache-2.0
"""Cross-rank ranking and execution accounting with explicit and independent CPU implementations."""

from dataclasses import replace
import os
import unittest
from unittest.mock import patch

import numpy as np

import aigpu_ccl as c
from aigpu_ccl import embedding, owner, retrieval as r
from aigpu_ccl.retrieval import activity, ranking
from managed_case import equal
from scoring_case import LIBRARY, Scores, queries, same


class Scoring(Scores):
    def test_exclusions_and_ties(self):
        self.setup()
        blocked = [[[1, 0, 2, 2, 1], [3, 0, 5, 2, 4]], [[0, 1, 2, 3, 4, 5]], []]
        for verify in (True, False):
            for metric in ("dot", "cosine"):
                actual = self.run_queries(queries(), blocked, metric=metric, verify=verify)
                report = actual[0].work.execution.group
                self.assertEqual(report.active, 2)
                self.assertEqual(report.counters.considered, 4)
                self.assertEqual(report.counters.norm_products, 0 if metric == "dot" else 30)
                np.testing.assert_array_equal(actual[1].matches.counts, 0)
                self.assertGreater(report.counters.sentinels, 0)

    def test_zero_batch_and_padding(self):
        self.setup(data=np.ones((1, 3), "f4"), lengths=(0, 1, 0), k=1)
        for inputs in ([np.empty((0, 3), "f4")] * 3, queries()):
            actual = self.run_queries(inputs, metric="cosine")
            self.assertEqual(actual[0].work.execution.group.active, 0)
            self.assertEqual(actual[0].work.execution.group.counters,
                             r.Counters(filtered=sum(map(len, inputs))))
            self.assertTrue(all(np.all(x.matches.ids == -1) for x in actual))

    def test_cancellation_and_extremes(self):
        large = np.finfo("f4").max
        tiny = np.finfo("f4").smallest_subnormal
        values = [[large, tiny, -large], [-large, 0., large], [0., 0., 0.],
                  [0., tiny, 0.], [large, 2., -large], [-tiny, 2., -tiny]]
        self.setup(data=np.array(values, "f4"), lengths=(2, 4), k=6, padding=None)
        vectors = [np.array([[large, tiny, large]], "f4"), np.ones((1, 3), "f4")]
        answers = self.run_queries(vectors)
        matches = answers[0].matches
        np.testing.assert_equal(matches.ids, [[4, 0, 3, 1, 2, 5]])
        self.assertEqual(matches.scores[0, 1], float(tiny) ** 2)
        self.run_queries(vectors, metric="cosine")

    def test_random_fp16(self):
        rng = np.random.default_rng(42)
        self.setup(data=rng.normal(size=(41, 23)).astype("f2"),
                   lengths=(1, 24, 16), padding=0, k=9)
        vectors = [rng.normal(size=(4+i, 23)).astype("f4") for i in range(self.size)]
        blocked = [[rng.integers(0, 41, size=12) for _ in group] for group in vectors]
        answers = self.run_queries(vectors, blocked)
        self.assertGreater(answers[0].work.execution.group.counters.replacements, 0)
        self.shards = [self.own(shard.freeze()) for shard in self.shards]
        self.run_queries(vectors, blocked, metric="cosine")

    @unittest.skipUnless(os.environ.get("AIGPU_TEST_ML_DTYPES"), "optional BF16 and FP8 dtypes")
    def test_encoded_tables(self):
        import ml_dtypes as ml
        self.setup()
        for dtype in (ml.bfloat16, ml.float8_e4m3fn, ml.float8_e5m2):
            data = self.data.astype(dtype)
            self.table = embedding.Table.split((1, 3, 2), 3, dtype=dtype)
            self.shards = self.distribute(self.table.placement, {self.table.name: data})
            self.index = r.Index(self.table, 5, padding=0, block_rows=2)
            self.run_queries(queries())

    def test_optimizer_mining(self):
        self.setup()
        states = [item.state for item in self.state()]
        before = [state.inspect() for state in states]
        labels = [np.array([2, 4], "i4"), np.array([1], "i4"), np.empty(0, "i4")]
        def train(i, plan):
            return plan.train(self.groups[i], states[i], queries()[i], labels[i],
                              temperature=.75, margin=.2)
        baseline = self.run_ranks(lambda i: train(i, self.index))
        candidates = self.run_ranks(lambda i: train(i, self.plan(i)))
        for i, result in enumerate(candidates):
            same(self, result.matches, baseline[i].matches)
            self.assertEqual(result.objective.mean, baseline[i].objective.mean)
            for key in ("queries", "rows", "local"):
                a = getattr(result.objective, key)
                b = getattr(baseline[i].objective, key)
                self.assertEqual(a.tobytes(), b.tobytes())
            self.assertEqual(result.work.exclusions, 3)
            equal(before[i], states[i].inspect())

    def test_profile_compatibility(self):
        self.setup()
        first = self.run_queries(queries())[0]
        other = self.run_queries(queries(), verify=False)[0]
        with self.assertRaises(ValueError):
            r.Profile.summarize((first.work, other.work))
        with self.assertRaises(ValueError):
            r.Profile.summarize((replace(first.work, execution=None),))
        with self.assertRaises(TypeError):
            r.Profile.summarize((), group=1)
        self.assertIsNone(r.Profile.summarize(()))


class Validation(Scores):
    def setUp(self):
        super().setUp()
        self.setup()

    def issue(self, i, plan=None, **opts):
        plan = plan or self.plan(i)
        return plan.search(self.groups[i], self.shards[i], queries()[i], **opts)

    def test_arguments(self):
        with self.assertRaisesRegex(ValueError, "dot and cosine"):
            self.plan(0, metric="l2")
        with self.assertRaises(TypeError):
            r.Scorer("simx")
        with self.assertRaises(TypeError):
            self.plan(0, verify=1)
        with self.assertRaises(TypeError):
            replace(self.index, scorer=self.engines[0])
        with self.assertRaises(TypeError):
            self.index.forecast(1, [0, 1, 2])

    def test_mixed_verification(self):
        self.reject(lambda i: self.issue(i, self.plan(i, verify=not i)), (ValueError,))

    def test_mixed_selection(self):
        self.reject(lambda i: self.issue(i, self.index if i else self.plan(i)), (ValueError,))

    def test_busy_owner(self):
        shape = owner.Shape(1, 0, 1, 2, 1, 1, 1)
        query = np.array([[1., 3.]], "f4")
        with self.engines[0].begin(shape, query) as scan:
            errors = self.reject(self.issue, (c.CollectiveError,))
            self.assertEqual(errors[0].status, c.Status.INVALID_ORDER)
            scan.push(0, query)
            self.assertEqual(scan.finish().scores[0, 0], 10.)

    def test_closed_owner(self):
        self.engines[0].close()
        errors = self.reject(self.issue, (c.CollectiveError,))
        self.assertEqual(errors[0].status, c.Status.INVALID_HANDLE)

    def test_pinned_product_limit(self):
        small = owner.Limits(device_bytes=0, products=35)
        self.engines[0] = self.own(owner.Engine.host(LIBRARY, limits=small))
        errors = self.reject(lambda i: self.issue(i, self.plan(i, fit=True)), (c.CollectiveError,))
        self.assertEqual(errors[0].status, c.Status.RESOURCE_LIMIT)

    def test_insufficient_metadata(self):
        self.start(3, limits=c.Limits(metadata_bytes=127))
        errors = self.reject(self.issue, (ValueError,))
        self.assertIn("owner receipts", " ".join(map(str, errors)))

    def test_review_damage(self):
        complete = owner.Scan.finish
        def wrong(scan):
            result = complete(scan)
            if scan.shape.first == 2 and result.entries.size:
                # The second query has a tied zero score across all
                # rows. Flip only the sign of its final answer.
                result.scores[1, -1] = -0.
            return result
        with patch.object(owner.Scan, "finish", wrong):
            errors = self.reject(self.issue, (r.Mismatch,))
        error = errors[0]
        self.assertEqual((error.rank, error.query, error.slot), (0, 1, 2))
        self.assertEqual(error.expected[0], error.observed[0])
        self.assertNotEqual(error.expected[1], error.observed[1])

    def test_owner_receipt_damage(self):
        pack = activity._encode
        def changed(plan, result):
            if plan.rank == 0:
                result = replace(result, filtered=result.filtered + 1)
            return pack(plan, result)
        with patch.object(activity, "_encode", changed):
            errors = self.reject(self.issue, (ValueError,))
        self.assertIn("eligibility", " ".join(map(str, errors)))

    def test_damaged_local_tile_aborts_and_releases_cursor(self):
        push = owner.Scan.push
        def stop(scan, first, tile):
            push(scan, first, tile)
            if scan.shape.first == 2 and scan.shape.owned:
                raise ValueError("stop after real tile")
        with patch.object(owner.Scan, "push", stop):
            self.reject(self.issue, (ValueError,))
        shape = owner.Shape(1, 0, 1, 2, 1, 1, 1)
        tile = np.array([[3., -5.]], "f4")
        with self.engines[0].begin(shape, tile) as scan:
            self.assertEqual(scan.inspect().pushes, 0)
            scan.push(0, tile)
            self.assertEqual(scan.finish().scores[0, 0], 34.)

    def test_scoring_disabled_preserves_reference(self):
        with patch.object(owner.Engine, "begin", side_effect=AssertionError("unexpected engine")):
            answers = self.execute(queries())
        self.assertTrue(all(item.work.execution is None for item in answers))

    def test_verification_disabled_skips_python_heaps(self):
        with patch.object(ranking.Reference, "push", side_effect=AssertionError("unexpected replay")):
            results = self.run_ranks(lambda i: self.issue(i, self.plan(i, verify=False)))
        self.assertEqual(results[0].work.execution.group.compared, 0)
