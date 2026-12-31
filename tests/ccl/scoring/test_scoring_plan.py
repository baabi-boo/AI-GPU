# SPDX-License-Identifier: Apache-2.0
"""Owner estimates versus exhaustive admission on dense, sparse and aliased inputs."""

from dataclasses import replace
import itertools
import unittest
from unittest.mock import patch

import numpy as np

import aigpu_ccl as c
from aigpu_ccl import embedding, managed, owner, retrieval as r
from aigpu_ccl.embedding.inputs import numeric
import aigpu_drm.tensor as t
from scoring_case import LIBRARY, Scores, same


class Plans(unittest.TestCase):
    def setUp(self):
        self.engine = self.enterContext(owner.Engine.host(LIBRARY))
        self.scorer = r.Scorer(self.engine, fit=True)
        self.table = embedding.Table.split((0, 17, 2), 7)
        self.index = r.Index(self.table, 4, padding=18, block_rows=16, scorer=self.scorer)
        self.counts = (2, 7, 1)

    def test_singleton_and_empty(self):
        idle = self.index.forecast(0, self.counts)
        self.assertEqual((idle.shape.owned, idle.plan.capacity), (0, 0))
        self.assertFalse(idle.adapted)
        self.assertEqual(list(idle.tiles()), [])
        end = self.index.forecast(2, self.counts)
        self.assertEqual((end.shape.owned, end.plan.capacity), (2, 1))
        self.assertEqual((end.plan.maximum_tile, end.tile_bytes, end.tile_span), (2, 56, 56))
        self.assertEqual((end.launches, end.issued_threads), (0, 0))
        self.assertEqual(end.reply_bytes, 160)
        self.assertEqual(list(end.tiles()), [(17, 2)])
        empty = self.index.forecast(1, (0, 0, 0))
        self.assertEqual(empty.plan.pairs, 0)
        self.assertEqual(list(empty.tiles()), [])
        with self.assertRaises(ValueError):
            self.index.forecast(0, self.counts, layout=t.Layout((1, 7), "f4"))

    def test_wide_queries_on_an_idle_owner(self):
        table = embedding.Table.split((0, 1), 4096)
        index = r.Index(table, 1, scorer=self.scorer)
        budget = managed.Budget(arrays=16512)
        work = index.forecast(0, (0, 1), budget=budget).work
        proposal = r.Batches(index).estimate(0, (0, 1), budget=budget)
        self.assertEqual(proposal.forecast.work, work)
        self.assertEqual(work.arrays, budget.arrays)
        queries = np.linspace(-1, 1, 4096, dtype="f4").reshape(1, -1)
        check = np.isfinite

        def bounded(values):
            # Each boolean mask entry consumes one byte. The idle
            # owner holds a complete gathered FP32 query and no tile.
            self.assertLessEqual(np.size(values), budget.arrays - queries.nbytes)
            return check(values)

        with patch.object(np, "isfinite", side_effect=bounded):
            for part in (queries[:0], queries):
                self.assertIs(numeric(part, part.shape, "queries"), part)
            for bad in (-np.inf, np.inf, np.nan):
                queries[0, 2047] = bad
                with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "nonfinite"):
                    numeric(queries, queries.shape, "queries")

    def test_arguments(self):
        for name, values in (
                ("rank", [3, -1, True]), ("counts", [(0, 0), None, (1, 2, False)]),
                ("exclusions", [(1, 2), (37, 0, 0), (2, -1, 1)]),
                ("layout", [t.Layout((17, 7), "f2"), t.Layout((18, 7), "f4")]),
                ("limits", [managed.Budget(), r.Limits(queries=9), r.Limits(products=1189)]),
                ("budget", [None, r.Limits(), managed.Budget(arrays=63)])):
            for invalid in values:
                settings = {"rank": 1, "counts": self.counts, name: invalid}
                with self.subTest(settings=settings), self.assertRaises((TypeError, ValueError)):
                    self.index.forecast(**settings)
        with self.assertRaises(ValueError):
            self.index.forecast(0, (0, 3, 1), exclusions=(1, 0, 0))

    def test_adaptive_height(self):
        fixed = replace(self.index, scorer=replace(self.scorer, fit=False))
        original = self.index.forecast(1, self.counts)
        self.assertEqual(original.attempts, 1)
        for bound in range(1, 17):
            expected = replace(fixed, block_rows=bound).forecast(1, self.counts)
            for budget in (managed.Budget(arrays=expected.work.arrays),
                           managed.Budget(tensor=t.Limits(bytes=28 * bound)),
                           managed.Budget(tensor=t.Limits(span=28 * bound))):
                chosen = self.index.forecast(1, self.counts, budget=budget)
                self.assertEqual(chosen.work, expected.work)
                self.assertEqual(chosen.plan, expected.plan)
                self.assertEqual(chosen.adapted, bound < 16)
                self.assertLessEqual(chosen.attempts, 6)
                self.assertEqual(sum(n for _, n in chosen.tiles()), 17)
                self.assertEqual(len(list(chosen.tiles())), chosen.plan.minimum_pushes)
                if bound < 16:
                    with self.assertRaises(ValueError):
                        fixed.forecast(1, self.counts, budget=budget)

    def test_storage_format(self):
        table = embedding.Table.split((0, 17, 2), 7, dtype="float16")
        plan = replace(self.index, table=table).forecast(1, self.counts)
        self.assertEqual(plan.tile_bytes, 16 * 7 * 2)
        self.assertEqual(plan.plan.products, 10 * 17 * 7)
        self.assertEqual(plan.shape.tile, 16)
        self.assertEqual(plan.work.candidates_sent, 40)

    def test_bounded_engine(self):
        estimate = self.index.forecast(1, self.counts)
        limits = owner.Limits(host_bytes=estimate.plan.host_bytes - 1, device_bytes=0)
        with owner.Engine.host(LIBRARY, limits=limits) as engine:
            index = replace(self.index, scorer=r.Scorer(engine, fit=True))
            with self.assertRaises(c.CollectiveError) as issue:
                index.forecast(1, self.counts)
            self.assertEqual(issue.exception.status, c.Status.RESOURCE_LIMIT)
            self.assertEqual(index.forecast(1, (2, 6, 1)).shape.queries, 9)

    def test_affine_run_limits(self):
        # Exhaustively compute every feasible tile height. A feasible
        # partition may use shorter windows, even when the naive final
        # tail would fail the same run limit.
        index = replace(self.index, block_rows=17)
        for row_step, col_step, cap in itertools.product(
                (0, 4, 8, -4, -16, -60), (0, -4, 12, 28, 68), (1, 6, 7, 16)):
            offset = max(0, -16 * row_step) + max(0, -6 * col_step)
            layout = t.Layout((17, 7), "f4", strides=(row_step, col_step), offset=offset)
            for byte_rows in (5, 11, 17):
                limits = t.Limits(runs=cap, bytes=7 * 4 * byte_rows)
                valid = set()
                possible = {0}
                for height in range(1, 18):
                    try:
                        t.Footprint(layout[:height], limits)
                    except ValueError:
                        continue
                    valid.add(height)
                for end in range(1, 18):
                    if any(end - n in possible for n in valid):
                        possible.add(end)
                settings = dict(layout=layout, budget=managed.Budget(tensor=limits))
                with self.subTest(strides=layout.strides, cap=cap, bound=byte_rows):
                    if 17 not in possible:
                        with self.assertRaises(ValueError):
                            index.forecast(1, self.counts, **settings)
                        continue
                    selected = index.forecast(1, self.counts, **settings)
                    self.assertEqual(selected.plan.maximum_tile, max(valid))
                    cursor = 0
                    for first, length in selected.tiles():
                        self.assertEqual(cursor, first)
                        self.assertIn(length, valid)
                        cursor += length
                    self.assertEqual(cursor, 17)


class Transfers(Scores):
    def test_interleaved_tail(self):
        # A translated 7 x 5 window over 19 real FP32 values.
        # Three adjacent rows coalesce every physical run. The
        # naive 5+2 split violates the single-run cap, 4+3 fits.
        values = np.arange(19, dtype="f4")
        dense = np.array([values[i:i+15:3] for i in range(7)], dtype="f4")
        self.setup(data=dense, lengths=(7,), k=5, padding=None)
        base = self.own(t.Tensor.from_array(self.leases[0], values))
        layout = t.Layout((7, 5), "f4", strides=(4, 12))
        with base.storage() as region:
            view = self.own(t.Tensor(region, layout))
        bundle = self.own(t.Bundle(self.leases[0], {self.table.name: view}))
        shard = self.own(self.table.local(0).bind(bundle))
        queries = dense[2:5]
        expected = self.index.search(self.groups[0], self.shards[0], queries)
        plan = self.plan(0, block_rows=7, fit=True)
        budget = managed.Budget(tensor=t.Limits(runs=1, bytes=100))
        forecast = plan.forecast(0, [3], layout=layout, budget=budget)
        self.assertEqual(list(forecast.tiles()), [(0, 4), (4, 3)])
        result = plan.search(self.groups[0], shard, queries, budget=budget)
        self.assertEqual(result.work.execution.forecast, forecast)
        self.assertEqual(result.work.execution.receipt.pushes, 2)
        same(self, result.matches, expected.matches)
        self.boards[0].audit()

    def test_read_reversed_features_and_rows(self):
        data = np.arange(41 * 3, dtype="f4").reshape(41, 3)
        self.setup(data=data.copy(), lengths=(41,), padding=None)
        tensor = self.own(t.Tensor.from_array(self.leases[0], data[::-1, ::-1].copy()))
        view = self.own(tensor[::-1, ::-1])
        bundle = self.own(t.Bundle(self.leases[0], {self.table.name: view}))
        shard = self.own(self.table.local(0).bind(bundle))
        budget = managed.Budget(tensor=t.Limits(span=65))
        index = self.plan(0, block_rows=20, fit=True)
        query = data[:2]
        expected = self.index.search(self.groups[0], self.shards[0], query)
        result = index.search(self.groups[0], shard, query, budget=budget)
        self.assertEqual(result.work.execution.forecast.plan.maximum_tile, 5)
        same(self, result.matches, expected.matches)
