# SPDX-License-Identifier: Apache-2.0
"""Dataset admission, agreement, scheduling and aborts before publishing a report."""

from itertools import product
import unittest

import numpy as np

import aigpu_ccl.evaluation as ev
import aigpu_ccl.managed as m
import aigpu_ccl.retrieval as rt
from aigpu_ccl.evaluation.aggregation import _exposure
from aigpu_ccl.evaluation.exposure import Catalog
from evaluation_case import Evaluation


class Controls(unittest.TestCase):
    def test_snapshot(self):
        ids = np.array([4, 1, 8, 2, 2], "u8")
        grades = np.array([1, 2, 3, 4, 5], "f4")
        cohorts = np.array([0, 1, 3], "i4")
        labels = ev.Judgments(np.array([0, 3, 4, 5]), ids, grades=grades, cohorts=cohorts)
        ids.fill(0)
        cohorts.fill(0)
        grades.fill(0)
        np.testing.assert_array_equal(labels.labels(0)[0], [1, 4, 8])
        np.testing.assert_array_equal(labels.labels(0)[1], [2, 1, 3])
        np.testing.assert_array_equal(labels.cohorts, [0, 1, 3])
        with self.assertRaises(ValueError):
            labels.ids.flags.writeable = True
        with self.assertRaises(ValueError):
            labels.labels(-1)

    def test_reject_labels(self):
        for boundaries, ids in (([1, 2], [1, 2]), ([0, 2, 1, 2], [1, 2]),
                                ([0, 2], [1, 1]), ([0, 2], [1, -2]),
                                ([0, 1], [1, 2]), ([[0, 1]], [1]), ([0], [[1]])):
            with self.assertRaises(ValueError):
                ev.Judgments(np.asarray(boundaries), np.asarray(ids))
        for key, values in (("grades", ([0], [-1, 1], [51, 2], [1, np.inf])),
                            ("weights", ([1], [-1, 2], [1, 1e-45], [1, np.nan], [1e13, 0]))):
            for value in values:
                with self.assertRaises(ValueError):
                    ev.Judgments.single(np.array([1, 2]), **{key: np.array(value, "f8")})
        with self.assertRaises(TypeError):
            ev.Judgments.single(np.array([2]), grades=np.array([1]))
        with self.assertRaises(TypeError):
            ev.Judgments.single(np.array([2], dtype="f4"))
        with self.assertRaises(ValueError):
            ev.Judgments.single(np.array([2]), max_bytes=10)

    def test_policy(self):
        for cutoffs in ((), (1, 1), (3, 2), (0,), (65537,), tuple(range(1, 34)), (True,)):
            with self.assertRaises((ValueError, TypeError)):
                ev.Policy(cutoffs)
        for names in (("all",), ("a", "a"), ("",), (" edge",), ("b\n",), ("x" * 65,)):
            with self.assertRaises(ValueError):
                ev.Policy((1,), names)
        for option in ("gain", "empty", "filtered"):
            with self.assertRaises(ValueError):
                ev.Policy((1,), **{option: "other"})
        with self.assertRaises(ValueError):
            ev.Resources(queries=0)
        with self.assertRaises(TypeError):
            ev.Resources(batch=m.Budget())

    def test_invalid_histogram(self):
        # The only assignment for four positions on three items
        # with peak two is (2,1,1), up to permutation.
        values = [4, 3, 2, 6., 2 * np.log(2.)]
        result = _exposure(values, 8, 2, 4)
        self.assertEqual(result.unique, 3)
        for column, wrong in enumerate((5, 4, 1, 5, 1)):
            changed = values.copy()
            changed[column] = wrong
            with self.assertRaises(ValueError):
                _exposure(changed, 8, 2, 4)

    def test_balancing(self):
        for counts in product(range(4), repeat=3):
            order = [rank for step in range(max(counts))
                     for rank, n in enumerate(counts) if n > step]
            for capacity in (1, 2, 3, 4, 6, 20):
                schedule = ev.Schedule(counts, capacity)
                for rank in range(3):
                    seen = 0
                    rounds = list(schedule.windows(rank))
                    self.assertEqual(len(rounds), schedule.rounds)
                    for item in rounds:
                        first = capacity * item.ordinal
                        batch = order[first:first + capacity]
                        self.assertEqual(item.counts, tuple(batch.count(i) for i in range(3)))
                        self.assertEqual(item.start, seen)
                        seen += batch.count(rank)
                        self.assertEqual(item.stop, seen)
                    self.assertEqual(seen, counts[rank])
        large = ev.Schedule([1 << 21, 0, 1, 1], 1 << 20)
        self.assertEqual(large.rounds, 3)
        self.assertEqual(list(large.windows(0))[-1].counts, (2, 0, 0, 0))


class Abort(Evaluation):
    def bad(self, *, plan=None, label=None, **kw):
        self.begin()
        default = ev.Evaluator(self.index, capacity=2)
        def run(i):
            controls = kw if i == 0 else {}
            evaluator = plan(self.index) if i == 0 and plan else default
            queries = np.ones((2, 2), dtype="f4")
            truth = label if i == 0 and label is not None else ev.Judgments.single(np.array([1, 3]))
            return evaluator.run(self.groups[i], self.shards[i], queries, truth, **controls)
        return self.reject(run, (TypeError, ValueError))

    def test_query_count(self):
        self.bad(resources=ev.Resources(queries=4))

    def test_product_budget(self):
        self.bad(resources=ev.Resources(products=32))

    def test_histogram_budget(self):
        self.bad(resources=ev.Resources(ownership=1))

    def test_batch_budget(self):
        self.bad(resources=ev.Resources(batch=rt.Limits(queries=1)))

    def test_array_budget(self):
        self.bad(budget=m.Budget(arrays=512))

    def test_schedule_budget(self):
        self.bad(resources=ev.Resources(rounds=2))

    def test_capacity(self):
        self.bad(plan=lambda index: ev.Evaluator(index, capacity=3))

    def test_scoring_policy(self):
        self.bad(plan=lambda index: ev.Evaluator(index, ev.Policy((4,), gain="exponential"),
                                                   capacity=2))

    def test_cutoff(self):
        self.begin()
        with self.assertRaises(ValueError):
            ev.Evaluator(self.index, ev.Policy((5,)), capacity=2)

    def test_generation(self):
        self.bad(context=b"stale")

    def test_filtered(self):
        self.bad(exclude=(np.array([0, 0, 1]), np.array([3])))

    def test_padding(self):
        self.bad(label=ev.Judgments.single(np.array([0, 1])))

    def test_undeclared_cohort(self):
        self.bad(label=ev.Judgments.single(np.array([1, 1]), cohorts=np.array([0, 0])))

    def test_missing_truth(self):
        self.begin()
        program = ev.Evaluator(self.index, ev.Policy((1, 4), empty="error"))
        def run(i):
            labels = ev.Judgments.single(np.array([1]), grades=np.array([float(i)]))
            return program.run(self.groups[i], self.shards[i], np.ones((1, 2), "f4"), labels)
        self.reject(run, (ValueError,))

    def test_packet_guards(self):
        self.begin()
        window = ev.Window(0, 0, 1, (1, 0, 0))
        first, end = self.table.interval(0)
        good = (first, 1, 0, 1)
        for records in ([(first, 1, 0, 0)], [(end, 1, 0, 1)], [(first, 0, 0, 1)],
                        [(first, 1, 2, 1)], [(first, 1, 0, 2)], [good, good],
                        [good, (first + 1, 1, 0, 1)], [good, (first, 2, 1, 1)]):
            catalog = Catalog(self.index, ev.Policy((1, 4), ("a", "b")), 0, ev.Resources())
            with self.assertRaises(ValueError):
                catalog.receive(np.array(records, dtype="u4"), (len(records), 0, 0), window)
