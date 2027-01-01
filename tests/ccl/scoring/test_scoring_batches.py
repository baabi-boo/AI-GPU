# SPDX-License-Identifier: Apache-2.0
"""Adaptive collective admission for complete datasets over one immutable capture."""

from dataclasses import replace
import unittest
from unittest.mock import patch

import numpy as np

import aigpu_ccl as c
from aigpu_ccl import embedding, managed, owner, retrieval as r
from aigpu_ccl.managed.protocol import Transaction
from scoring_case import LIBRARY, Scores, filters, same


def vectors():
    return [np.zeros((1, 3), "f4"), np.arange(21, dtype="f4").reshape(7, 3),
            np.array([[1, 2, -1], [0, 0, 0]], "f4")]


DENIED = [[[1, 0, 1]], [[1, 2, 2], [], [], [0], [1], [2], [1, 4]], [[], [5]]]


class Capacity(unittest.TestCase):
    def setUp(self):
        engine = self.enterContext(owner.Engine.host(LIBRARY))
        table = embedding.Table.split((12, 0, 5), 4)
        self.index = r.Index(table, 3, scorer=r.Scorer(engine, fit=True), block_rows=7)
        self.batches = r.Batches(self.index)
        self.counts = (2, 7, 10)

    def test_ceiling(self):
        for limit, expected in ((r.Limits(queries=5), 5), (r.Limits(products=400), 8),
                                (r.Limits(exclusions=26), 6), (r.Limits(), 19)):
            result = self.batches.estimate(0, self.counts, exclusions=(1, 4, 0), peak=4, limits=limit)
            self.assertEqual(result.capacity, expected)
            self.assertEqual(result.forecast.plan.products, 48 * expected)
            self.assertEqual(result.forecast.work.local_queries, 2)
            self.assertEqual(result.forecast.work.exclusions, expected * 4)
            self.assertEqual(result.forecast.plan.pairs, 3 * expected)

    def test_array_budget(self):
        # At the exact budget for n queries with one row per tile,
        # n+1 queries cannot fit even after adapting the table scan.
        for rank in range(3):
            for n in (1, 2, 5, 12, 16, 19):
                single = replace(self.batches, index=replace(self.index, block_rows=1))
                expected = single.estimate(rank, self.counts, limits=r.Limits(queries=n))
                cap = expected.retained + expected.forecast.work.arrays
                budget = managed.Budget(arrays=cap)
                proposal = self.batches.estimate(rank, self.counts, budget=budget)
                self.assertEqual(proposal.capacity, n)
                self.assertLessEqual(proposal.attempts, 7)
                self.assertEqual(proposal.forecast.work.arrays, expected.forecast.work.arrays)
                less = replace(budget, arrays=budget.arrays - 1)
                if n > 1:
                    lower = self.batches.estimate(rank, self.counts, budget=less)
                    self.assertEqual(lower.capacity, n - 1)
                else:
                    with self.assertRaises(ValueError):
                        self.batches.estimate(rank, self.counts, budget=less)

    def test_owner_budget(self):
        probe = self.batches.estimate(2, self.counts, limits=r.Limits(queries=7))
        allocated = probe.forecast.plan.host_bytes
        limits = owner.Limits(host_bytes=allocated, device_bytes=0)
        with owner.Engine.host(LIBRARY, limits=limits) as engine:
            index = replace(self.index, scorer=r.Scorer(engine))
            agreed = r.Batches(index).estimate(2, self.counts)
            self.assertEqual(agreed.capacity, 7)
            self.assertEqual(agreed.forecast.plan.host_bytes, allocated)
        limited = replace(limits, products=19)
        with owner.Engine.host(LIBRARY, limits=limited) as engine:
            index = replace(self.index, scorer=r.Scorer(engine))
            with self.assertRaisesRegex(ValueError, "single query"):
                r.Batches(index).estimate(2, self.counts)

    def test_bounds(self):
        with self.assertRaises(ValueError):
            r.Batches(replace(self.index, scorer=None))
        for kwargs in (dict(queries=8), dict(rounds=2), dict(products=911)):
            with self.assertRaises(ValueError):
                replace(self.batches, **kwargs).estimate(0, self.counts, limits=r.Limits(queries=9))
        for denied, peak in (((1, 0, 2), 3), ((0, 1, 2), 0), ((8, 1, 3), 3),
                             ((1, 1, 1), True), ((0, 0), 1), ((0, -1, 1), 1)):
            with self.assertRaises((TypeError, ValueError)):
                self.batches.estimate(0, self.counts, exclusions=denied, peak=peak)
        with self.assertRaisesRegex(ValueError, "single query"):
            self.batches.estimate(0, self.counts, exclusions=(4, 6, 0), peak=5,
                                  limits=r.Limits(exclusions=4))


class Collective(Scores):
    def setUp(self):
        super().setUp()
        self.setup()
        self.plans = [self.plan(i, fit=True, metric="cosine", block_rows=i+1)
                      for i in range(self.size)]
        self.batches = [r.Batches(plan) for plan in self.plans]
        self.query = vectors()
        self.limits = [r.Limits(queries=n) for n in (4, 2, 3)]

    def call(self, i, **kwargs):
        return self.batches[i].search(self.groups[i], self.shards[i], self.query[i],
                                      exclude=filters(DENIED[i]), limits=self.limits[i],
                                      context=b"first", **kwargs)

    def test_several_rounds(self):
        expected = self.execute(self.query, blocked=DENIED, index=replace(self.index, metric="cosine"))
        results = self.run_ranks(self.call)
        for i, item in enumerate(results):
            self.receipt(item.receipt, i, 0)
            self.assertEqual(item.context, b"first")
            self.assertEqual(item.counts, (1, 7, 2))
            self.assertEqual(item.exclusions, (1, 6, 1))
            self.assertEqual(item.peak, 2)
            self.assertEqual(item.capacity, 2)
            self.assertEqual(item.bottlenecks, (1,))
            self.assertEqual(item.capacities, (4, 2, 3))
            self.assertEqual(item.proposal, self.batches[i].estimate(
                i, item.counts, exclusions=item.exclusions, peak=2, limits=self.limits[i]))
            self.assertEqual(len(item.rounds), 5)
            self.assertEqual(sum(part.local_queries for part in item.rounds), len(self.query[i]))
            self.assertTrue(all(part.total_queries == 2 for part in item.rounds))
            same(self, item.matches, expected[i].matches)
            self.assertEqual(item.profile().samples, 5)
            self.assertEqual(item.profile(group=True).samples, 15)
            self.assertEqual(item.profile(group=True).active, 10)
            self.assertEqual(item.profile(group=True).counters.considered, 42)
            self.assertEqual(item.profile(group=True), results[0].profile(group=True))
            self.assertEqual(sum(stage.kind == "owner_scans" for stage in item.receipt.stages), 5)

    def test_original_live_snapshot(self):
        reference = self.run_ranks(self.call)
        search = r.Index._search
        source = self.shards[0]
        initial = source.versions()
        changed = []
        def write_after_first(index, tx, *args):
            result = search(index, tx, *args)
            if tx.rank == 0 and not changed:
                with source.bundle() as bundle, bundle.at(self.table.name) as tensor:
                    tensor.write(np.full(tensor.shape, -1., dtype="f4"))
                changed.append(True)
            return result
        with patch.object(r.Index, "_search", write_after_first):
            same_snapshot = self.run_ranks(self.call)
        self.assertNotEqual(initial, source.versions())
        later = self.run_ranks(self.call)
        for i in range(self.size):
            same(self, same_snapshot[i].matches, reference[i].matches)
        self.assertFalse(np.array_equal(later[1].matches.ids, reference[1].matches.ids))

    def test_no_queries(self):
        def search(i):
            return self.batches[i].search(self.groups[i], self.shards[i], self.query[i][:0])
        for page in self.run_ranks(search):
            self.assertEqual(page.capacity, 0)
            self.assertEqual(page.rounds, ())
            self.assertEqual(page.matches.scores.shape, (0, 3))
            self.assertIsNone(page.profile())

    def test_state_and_history(self):
        states = [part.state for part in self.state()]
        actual = self.run_ranks(lambda i: self.batches[i].search(
            self.groups[i], states[i], self.query[i], limits=r.Limits(queries=3)))
        expected = self.run_ranks(lambda i: self.plans[i].evaluate(
            self.groups[i], states[i], self.query[i]))
        for i, item in enumerate(actual):
            same(self, item.matches, expected[i].matches)
            self.assertEqual(item.context, states[i].identity)
            self.assertEqual(len(item.rounds), 4)
            self.assertEqual(item.rounds[-1].total_queries, 1)
        self.reject(lambda i: self.batches[i].search(
            self.groups[i], states[i], self.query[i], context=b"bad"), (ValueError,))

    def test_malformed_capacity(self):
        exchange = Transaction._gather
        def corrupt(tx, kind, data):
            records = list(exchange(tx, kind, data))
            if kind == "owner_capacity" and tx.rank == 1:
                records[2] = records[2][:4] + bytes(4)
            return records
        with patch.object(Transaction, "_gather", corrupt):
            self.reject(self.call, (ValueError,))

    def test_round_limit(self):
        self.batches[0] = replace(self.batches[0], rounds=3)
        self.reject(self.call, (ValueError,))

    def test_closed_observer(self):
        self.engines[1].close()
        errors = self.reject(self.call, (c.CollectiveError,))
        self.assertEqual(errors[1].status, c.Status.INVALID_HANDLE)
