# SPDX-License-Identifier: Apache-2.0
"""End-to-end distributed rankings against independent dense per-query scores."""

import numpy as np

import aigpu_ccl.evaluation as ev
import aigpu_ccl.sparse as sp
from evaluation_case import Evaluation, Query


def queries():
    return [
        [Query([1, 0], {2: 4, 3: 1, 1: 0}, .5, 1),
         Query([0, 0], {1: 1, 5: 1}, 2, 1, (1, 1, 4, 0)),
         Query([0, 1], {}, 3, 0),
         Query([1, 1], {1: 1}, 0, 0)],
        [],
        [Query([1, 0], {2: 1, 3: 2}, 1, 0, (2, 1, 3, 4, 5)),
         Query([1, 1], {1: 2.5, 4: 1.75}, .25, 1, (2, 3, 5, 4))],
    ]


class Quality(Evaluation):
    def test_grades_and_exclusions(self):
        self.begin()
        for empty in ("skip", "zero"):
            for filtered in ("retain", "drop"):
                policy = ev.Policy((1, 2, 4), ("seen", "new", "absent"),
                                   "exponential", empty, filtered)
                results = self.run_model(queries(), policy)
                report = results[0].report
                self.assertEqual(report.overall.dropped, 4 if filtered == "drop" else 0)
                self.assertEqual(report.overall.empty, 2 if filtered == "drop" else 1)
                self.assertEqual(report.overall.zero_weight, 1)
                self.assertEqual(report.cohort("all"), report.overall)
                self.assertEqual(report.cohort("absent").queries, 0)
                self.assertEqual(report[4].catalog.coverage, 1)
                with self.assertRaises(KeyError):
                    report.cohort("missing")
                with self.assertRaises(KeyError):
                    report[3]

    def test_randomized(self):
        generator = np.random.default_rng(842)
        data = generator.normal(size=(43, 6)).astype("f2")
        self.begin(data, lengths=(12, 0, 31), k=15, padding=5, metric="cosine")
        def question():
            items = generator.choice(np.delete(np.arange(43), 5), 15, replace=False)
            grades = generator.integers(0, 5, len(items))
            return Query(generator.normal(size=6), dict(zip(items, grades)),
                         float(generator.uniform(.2, 2)), int(generator.integers(0, 3)),
                         tuple(generator.integers(0, 43, 8)))
        batches = [[question() for _ in range(n)] for n in (8, 3, 6)]
        policy = ev.Policy((1, 3, 4, 11), ("east", "west", "north"), filtered="drop")
        expected = self.run_model(batches, policy, 17)[0].report
        for capacity in (1, 4, 16):
            report = self.run_model(batches, policy, capacity, keep=False)[0].report
            for k in policy.cutoffs:
                self.assertEqual(report[k].ndcg, expected[k].ndcg)
                self.assertEqual(report[k].catalog.unique, expected[k].catalog.unique)
                self.assertAlmostEqual(report[k].catalog.entropy, expected[k].catalog.entropy)

    def test_empty_ranking(self):
        self.begin(data=np.ones((1, 2), "f4"), lengths=(0, 1, 0), k=1)
        report = self.run_model([[], [Query([1, 1], {})], []], ev.Policy((1,)))[0].report
        self.assertEqual(report[1].catalog.coverage, 0)
        self.assertEqual(report.overall.used, 0)

    def test_empty_dataset(self):
        self.begin()
        results = self.run_model([[], [], []], ev.Policy((1, 4), ("unused",)))
        self.assertFalse(any(r.rounds for r in results))
        self.assertEqual(results[0].matches.ids.shape, (0, 4))
        self.assertEqual(results[0].report[1].hit_rate, 0)

    def test_sparse_state(self):
        self.begin(metric="l2")
        plan = sp.Optimizer(self.table, sp.Policy(sp.SGD(), rate=.125), padding=0)
        states = self.run_ranks(lambda i: plan.initialize(self.groups[i], self.shards[i],
                                                         self.leases[i]))
        policy = ev.Policy((1, 3), filtered="retain")
        shards = self.run_model(queries(), policy)
        sealed = self.run_model(queries(), policy, states=states)
        self.assertEqual(shards[0].report, sealed[0].report)
        self.assertEqual(states[0].state.updates, 0)

    def test_no_padding(self):
        self.begin(lengths=(6,), padding=None)
        runs = self.run_model([[Query([1, 1], {0: 4})] * 10], ev.Policy((1, 2)), 10)
        self.assertEqual(runs[0].exposure_bytes, 32)
        self.assertEqual(runs[0].report[1].catalog.top_share, 1.0)
        self.assertAlmostEqual(runs[0].report[2].catalog.effective_items, 2.0)

    def test_tiny_grades(self):
        self.begin()
        tiny = ev.Policy((1,), gain="exponential")
        # The scalar reference for this special case uses the
        # mathematical ratio directly. 2**1e-29 - 1 would round to 0.
        def run(i):
            query = np.array([[0, 1]], "f4")
            label = ev.Judgments.single(np.array([5]), grades=np.array([1e-29]))
            return ev.Evaluator(self.index, tiny).run(self.groups[i], self.shards[i], query, label)
        results = self.run_ranks(run)
        self.assertEqual(results[0].report[1].ndcg, 1.0)
