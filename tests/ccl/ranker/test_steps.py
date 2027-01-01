# SPDX-License-Identifier: Apache-2.0

from copy import copy
from dataclasses import replace
import math
import os
import unittest

import numpy as np

from aigpu_ccl import embedding as e, managed as m, ranker as r, sparse as s
from managed_case import equal
from ranker_case import ALL, DATA, Ranks, SCHEME


def examples(context):
    for session in DATA:
        for offset in range(1, len(session) - 1):
            ids = session[max(0, offset - context.width):offset]
            weights = [context.decay ** j for j in reversed(range(len(ids)))]
            yield ids, np.divide(weights, sum(weights)), session[offset]


def reference(weights, recipe, *, fixed=None):
    """Small dense, unsharded reference with every eligible item scored."""
    objective, selections, norms = [], [], []
    for i, (history, ratios, target) in enumerate(examples(recipe.context)):
        vector = ratios @ weights[history]
        scores = weights @ vector
        if fixed is None:
            exclude = {target, 5}
            if recipe.context.exclude_seen:
                exclude.update(history)
            active = sorted((j for j in range(6) if j not in exclude),
                            key=lambda j: (-scores[j], j))
            chosen = active[:recipe.negatives]
        else:
            chosen = fixed[i]
        selections.append(chosen)
        norms.append(sum(1 for _ in history))
        logits = [scores[target], *(scores[j] + recipe.margin for j in chosen)]
        scores = np.asarray(logits) / recipe.temperature
        objective.append(np.logaddexp.reduce(scores) - scores[0])
    return np.asarray(objective), selections, sum(norms)


def difference(weights, recipe, selection, delta=1e-5):
    """Take finite differences holding the discrete hard-negative selection fixed."""
    result = np.zeros_like(weights)
    for coord in np.ndindex(weights.shape):
        left = weights.copy()
        right = weights.copy()
        left[coord] -= delta
        right[coord] += delta
        a = reference(right, recipe, fixed=selection)[0]
        b = reference(left, recipe, fixed=selection)[0]
        result[coord] = (a.mean() - b.mean()) / (2 * delta)
    return result


class Updates(Ranks):
    def test_tied_gradient(self):
        self.start(4)
        table = e.Table.split((2, 3, 0, 1), 4).permute((3, 2, 0, 1))
        for exclude in (True, False):
            config = replace(SCHEME, context=r.Context(3, .625, exclude), batch_size=17, seed=None)
            trainer = self.trainer(config, policy=s.Policy(s.SGD(), .375), table=table)
            before = self.initial(trainer)
            weights = self.fields(before)["master"].astype("f8")
            original = [item.inspect() for item in before]
            losses, targets, count = reference(weights, config)
            gradient = difference(weights, config, targets)
            results = self.step(trainer, before)
            after = self.fields([item.state for item in results])
            np.testing.assert_allclose(after["master"], weights - .375 * gradient, atol=3e-8)
            self.assertAlmostEqual(results[0].mean, losses.mean(), places=7)
            self.assertEqual(results[0].counts.targets, ALL.training)
            self.assertEqual(results[0].counts.context_items, count)
            self.assertEqual(results[0].counts.negatives, sum(map(len, targets)))
            self.assertAlmostEqual(results[0].observation.norm, np.linalg.norm(gradient), places=6)
            self.assertEqual(after["visits"].tolist(), [1, 1, 1, 1, 1, 0])
            for i, result in enumerate(results):
                current = result.window.local
                np.testing.assert_allclose(result.local, losses[current], rtol=1e-6)
                self.assertFalse(result.local.flags.writeable)
                for j, selected in enumerate(targets[current]):
                    self.assertEqual(result.negatives.ids[j, :len(selected)].tolist(), selected)
                self.assertEqual(result.activity.logical_reads,
                                 16 * (result.activity.context.owner_rows
                                       + result.activity.candidates.owner_rows))
                self.assertEqual(len(result.update.sample_weights), 2)
                self.assertEqual(result.observation.batches, 2)
                self.assertTrue(result.observation.applied)
                equal(before[i].inspect(), original[i])
                with copy(result) as kept:
                    result.close()
                    self.assertFalse(kept.state.closed)
                    self.assertEqual(kept.state.updates, 1)
                self.assertTrue(kept.state.closed)

    def test_unopposed(self):
        self.start(3)
        data = r.Sessions.from_sequences([[0, 1, 0]], 2)
        plan = self.trainer(r.Options(), policy=s.Policy(s.SGD()), corpus=data, padding=None)
        before = self.initial(plan)
        results = self.step(plan, before)
        self.assertEqual(results[0].mean, 0)
        self.assertEqual(results[0].counts, r.Counts(1, 1, 0, 0, 1))
        self.assertEqual(results[-1].local.size, 0)
        self.assertTrue(results[0].observation.applied)
        self.assertEqual(results[0].observation.norm, 0)
        for item, initial in zip(results, before):
            if initial.inspect():
                np.testing.assert_equal(initial.inspect()["master"], item.state.inspect()["master"])
                self.assertEqual(item.state.inspect()["visits"].tolist(), [1])

    def test_tail_epoch(self):
        self.start(4)
        plan = self.trainer(replace(SCHEME, batch_size=5))
        state = self.initial(plan)
        for i in range(3):
            step = self.step(plan, state, resources=r.Resources(block_rows=1))
            self.assertEqual(step[0].window.epoch, i // 3)
            self.assertEqual(step[0].window.first, 5 * i)
            self.assertEqual(step[0].counts.targets, 5 if i < 2 else 1)
            state = [item.state for item in step]
        self.assertEqual(step[-1].window.local_size, 0)
        next_epoch = self.step(plan, state)
        self.assertEqual(next_epoch[0].window.epoch, 1)

    def test_train_separable_pairs(self):
        self.start(2)
        sessions = r.Sessions.from_sequences([[0, 1, 0, 1], [2, 3, 2, 3],
                                             [4, 5, 4, 5]], 6)
        recipe = r.Options(r.Context(1), batch_size=6, negatives=4)
        model = self.trainer(recipe, policy=s.Policy(s.AdamW(), .3), corpus=sessions, padding=None)
        state = self.initial(model, seed=12)
        losses = []
        for _ in range(10):
            step = self.step(model, state)
            state = [item.state for item in step]
            losses.append(step[0].mean)
        self.assertLess(losses[-1], losses[0] / 100)
        measured = self.run_ranks(lambda i: model.evaluate(self.groups[i], state[i], keep=True))
        self.assertEqual(measured[0].report[1].hits, 3)

    def test_counter_based_seed(self):
        self.start(3)
        plan = self.trainer()
        states = self.initial(plan, seed=(1 << 64) - 1)
        initial = self.fields(states)
        self.assertTrue(np.all(initial["master"][:-1] != 0.))
        self.assertFalse(initial["master"][-1].any())
        self.start(4)
        other = self.trainer(table=e.Table.split((0, 2, 0, 4), 4).permute((3, 0, 1, 2)))
        equal(self.fields(self.initial(other, seed=(1 << 64) - 1)), initial)
        self.assertFalse(np.array_equal(initial["master"], self.fields(self.initial(other))["master"]))

    def test_collective_veto(self):
        self.start()
        model = self.trainer(policy=s.Policy(s.SGD(), rate=1e10),
                             table=e.Table.balanced(6, 4, self.size, dtype="float16"))
        states = self.initial(model)
        twice = []
        for attempt in range(2):
            step = self.step(model, states)
            self.assertEqual(step[0].observation.status, "skipped")
            self.assertTrue(step[0].observation.failures)
            self.assertEqual(step[0].state.updates, 0)
            self.assertEqual(step[0].state.identity, states[0].identity)
            self.assertEqual(step[0].window, model.schedule.window(0, 0, 3))
            twice.append(step[0].mean)
        self.assertEqual(*twice)

    def test_zero_precision(self):
        self.start(2)
        model = self.trainer(table=e.Table.balanced(6, 4, 2, dtype="float16"))
        errors = self.reject(lambda i: model.initialize(
            self.groups[i], self.leases[i], seed=5, radius=1e-12), (ValueError,))
        self.assertTrue(any("round to zero" in str(error) for error in errors))

    @unittest.skipUnless(os.getenv("AIGPU_TEST_ML_DTYPES"), "optional low precision dtypes")
    def test_reduced_precision(self):
        import ml_dtypes
        self.start(2)
        for dtype in (ml_dtypes.bfloat16, ml_dtypes.float8_e4m3fn, ml_dtypes.float8_e5m2):
            table = e.Table.balanced(6, 4, 2, dtype=dtype)
            plan = self.trainer(table=table)
            states = self.initial(plan)
            result = self.step(plan, states)
            self.assertTrue(result[1].observation.applied)
            self.assertTrue(math.isfinite(result[1].mean))
            with result[0].state.model() as weights:
                value = weights.arrays()[table.name]
                self.assertEqual(value.dtype, dtype)
                reference = result[0].state.inspect()["master"].astype(dtype)
                np.testing.assert_equal(value, reference)


class Agreement(Ranks):
    def test_different_seed(self):
        self.start()
        plan = self.trainer()
        self.reject(lambda i: plan.initialize(self.groups[i], self.leases[i], seed=i), (ValueError,))

    def test_different_sessions(self):
        self.start()
        plan = self.trainer()
        other = self.trainer(corpus=r.Sessions.from_sequences(DATA[::-1], 6))
        states = self.initial(plan)
        self.reject(lambda i: (plan if i else other).step(self.groups[i], states[i], self.leases[i]),
                    (ValueError,))
        self.assertTrue(all(not state.closed and not state.updates for state in states))

    def test_held_memory(self):
        self.start(2)
        plan = self.trainer()
        states = self.initial(plan)
        before = self.fields(states)
        self.reject(lambda i: plan.step(self.groups[i], states[i], self.leases[i],
                                        budget=m.Budget(arrays=4096) if i else m.Budget()),
                    (ValueError,))
        equal(self.fields(states), before)

    def test_stale_state(self):
        self.start()
        plan = self.trainer()
        states = self.initial(plan)
        new = self.step(plan, states)
        self.reject(lambda i: plan.step(self.groups[i], states[i] if i else new[i].state,
                                        self.leases[i]), (ValueError,))
