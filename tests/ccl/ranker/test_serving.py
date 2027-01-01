# SPDX-License-Identifier: Apache-2.0

from dataclasses import replace
import math
from unittest.mock import patch

import numpy as np

import aigpu_ccl as c
from aigpu_ccl import evaluation, managed, ranker as r, retrieval
from aigpu_ccl.ranker.prediction import _contexts

from ranker_case import DATA, Ranks, SCHEME


def packed(sequences):
    ids = np.asarray([v for history in sequences for v in history], dtype="<u4")
    bounds = np.cumsum([0] + [len(h) for h in sequences], dtype="<i8")
    return ids, bounds


def score(table, context, history, forbidden):
    items = history[-context.width:]
    weights = np.asarray([context.decay ** j for j in reversed(range(len(items)))])
    weights = (weights / weights.sum()).astype("f4")
    query = (weights.astype("f8") @ table[items]).astype("f4")
    scores = table.astype("f8") @ query
    hidden = set(forbidden) | {5}
    if context.exclude_seen:
        hidden.update(items)
    order = sorted((i for i in range(len(table)) if i not in hidden),
                   key=lambda index: (-scores[index], index))
    return items, weights, order, scores[order]


HISTORY = [
    [[2, 1, 2, 2], [0, 1]],
    [],
    [[1], [0, 1, 1, 4], [1, 0, 3, 4, 1]],
]
BLOCKED = [
    [[0, 1, 1], [2, 3, 4]],
    [],
    [[0, 2, 4], [2, 4], [4]],
]


class Prediction(Ranks):
    def setUp(self):
        super().setUp()
        self.start()
        self.model = self.trainer()
        self.states = self.initial(self.model)

    def predict(self, i, *, trainer=None, states=None, suppress=True, **kwargs):
        plan = trainer or self.model
        inputs = states or self.states
        if suppress:
            denied, offsets = packed(BLOCKED[i])
            kwargs["exclude"] = offsets, denied
        return plan.recommend(self.groups[i], inputs[i], *packed(HISTORY[i]), k=6, **kwargs)

    def test_dot_products_and_additive_scores(self):
        data = self.fields(self.states)["master"]
        answers = self.run_ranks(lambda i: self.predict(i, explain=True, call=c.Call(tag=11)))
        for i, part in enumerate(answers):
            self.receipt(part.receipt, i, 11)
            self.assertEqual(part.identity, self.states[i].identity)
            self.assertEqual(part.matches.counts.size, len(HISTORY[i]))
            self.assertEqual(part.search.total_queries, 5)
            self.assertEqual(part.search.local_queries, len(HISTORY[i]))
            self.assertEqual(part.updates, 0)
            self.assertFalse(part.attributions.contributions.flags.writeable)
            for j, history in enumerate(HISTORY[i]):
                items, weights, expected, scores = score(data, SCHEME.context, history, BLOCKED[i][j])
                count = int(part.matches.counts[j])
                self.assertEqual(part.matches.ids[j].tolist(), expected + [-1] * (6 - count))
                np.testing.assert_allclose(part.matches.scores[j, :count], scores, atol=1e-15)
                self.assertTrue(np.all(np.isneginf(part.matches.scores[j, count:])))
                self.assertEqual(part.attributions.matrix(j).shape, (count, len(items)))
                with self.assertRaises(ValueError):
                    part.explain(j, count)
                for k, row in enumerate(expected):
                    result = part.explain(j, k)
                    self.assertEqual(result.row, row)
                    self.assertEqual(result.items.tolist(), items)
                    np.testing.assert_equal(result.weights, weights)
                    contributions = (data[items].astype("f8") @ data[row]) * weights
                    np.testing.assert_allclose(result.contributions, contributions, atol=1e-15)
                    self.assertEqual(set(result.by_item()), set(items))
                    self.assertAlmostEqual(math.fsum(result.by_item().values()) + result.residual,
                                           scores[k], places=14)
        self.assertEqual(answers[0].matches.counts.tolist(), [2, 0])
        self.assertGreater(abs(answers[0].explain(0, 0).residual), 0)
        self.assertFalse(answers[1].attributions.contributions.size)

    def test_eligibility(self):
        all_options = replace(SCHEME, context=replace(SCHEME.context, exclude_seen=False))
        trainer = self.trainer(all_options)
        states = self.initial(trainer)
        for deny in (False, True):
            replies = self.run_ranks(lambda i: self.predict(i, trainer=trainer, states=states, suppress=deny))
            for i, part in enumerate(replies):
                for j, blocked in enumerate(BLOCKED[i]):
                    expected = set(range(5)) - (set(blocked) if deny else set())
                    returned = part.matches.ids[j, :part.matches.counts[j]]
                    self.assertEqual(set(returned.tolist()), expected)
                self.assertIsNone(part.attributions)
                with self.assertRaises(ValueError):
                    part.explain(0, 0)

    def test_disagreement(self):
        self.reject(lambda i: self.predict(i, explain=bool(i)), (ValueError,))

    def test_budget(self):
        resources = r.Resources(explanations=0)
        self.reject(lambda i: self.predict(i, explain=True, resources=resources), (ValueError,))

    def test_all_empty(self):
        replies = self.run_ranks(lambda i: self.model.recommend(
            self.groups[i], self.states[i], *packed([]), k=4, explain=True))
        self.assertTrue(all(reply.matches.ids.shape == (0, 4) for reply in replies))

    def test_history_bounds(self):
        for data in ([[5, 1, 2, 3]], [[-1]], [[]], [[6]]):
            self.start(2)
            states = self.initial(self.trainer())
            model = self.trainer()
            self.reject(lambda i: model.recommend(
                self.groups[i], states[i], np.array(data[0], dtype="i8"),
                np.array([0, len(data[0])]), k=2), (ValueError,))

    def test_long_history_validation_scratch(self):
        plan = self.trainer(replace(SCHEME, context=r.Context(1)))
        ids = np.ones(65536, dtype="u4")
        offsets = np.array([0, ids.size], dtype="i8")
        budget = managed.Budget(arrays=4096)
        any_value = np.any
        largest = 0

        def measure(values, *args, **kwargs):
            nonlocal largest
            largest = max(largest, values.nbytes)
            return any_value(values, *args, **kwargs)

        with patch.object(np, "any", measure):
            result = _contexts(plan, ids, offsets, r.Resources(), budget)
        self.assertEqual(result.ids.tolist(), [1])
        self.assertGreater(largest, 0)
        self.assertLessEqual(largest + offsets.nbytes, budget.arrays)
        ids[64000] = 5
        with self.assertRaisesRegex(ValueError, "padding"):
            _contexts(plan, ids, offsets, r.Resources(), budget)

    def test_exclusions(self):
        self.reject(lambda i: self.predict(i, resources=r.Resources(search=retrieval.Limits(exclusions=2))),
                    (ValueError,))

    def test_validation_never_leaks_answer(self):
        for skip in (False, True):
            context = r.Context(2, decay=.875, exclude_seen=skip)
            model = self.trainer(replace(SCHEME, context=context))
            replies = self.run_ranks(lambda i: model.evaluate(
                self.groups[i], self.states[i], cutoffs=(1, 3, 5), keep=True, capacity=1,
                resources=r.Resources(block_rows=i + 1)))
            global_report = replies[0].report
            self.assertEqual(global_report.overall.queries, 4)
            self.assertEqual(global_report.cohort("new").queries, 2)
            self.assertEqual(global_report.cohort("repeat").queries, 2)
            self.assertEqual(global_report.cohort("repeat")[5].hits, 0 if skip else 2)
            self.assertEqual(global_report[5].recall, .5 if skip else 1)
            weights = self.fields(self.states)["master"]
            for i, reply in enumerate(replies):
                self.receipt(reply.receipt, i, 0)
                self.assertEqual(reply.updates, 0)
                self.assertEqual(reply.report.json(), global_report.json())
                self.assertEqual(reply.stop - reply.start, len(reply.matches.counts))
                self.assertEqual(len(reply.result.rounds), 4)
                for j, session in enumerate(DATA[reply.start:reply.stop]):
                    _, _, ids, expected = score(weights, context, session[:-1], ())
                    count = len(ids)
                    self.assertEqual(reply.matches.ids[j, :count].tolist(), ids)
                    np.testing.assert_allclose(reply.matches.scores[j, :count], expected, atol=1e-15)

    def test_validation_limit(self):
        self.reject(lambda i: self.model.evaluate(
            self.groups[i], self.states[i], evaluation_limits=evaluation.Resources(queries=3)),
            (ValueError,))

    def test_validation_product_limit(self):
        self.reject(lambda i: self.model.evaluate(
            self.groups[i], self.states[i], resources=r.Resources(search=retrieval.Limits(products=1))),
            (ValueError,))
