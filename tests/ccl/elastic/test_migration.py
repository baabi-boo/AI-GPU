# SPDX-License-Identifier: Apache-2.0
"""Live optimizer handoff including counter, lineage and partial-window preservation."""

from copy import copy

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.elastic as e
import aigpu_ccl.embedding as emb
import aigpu_ccl.managed as m
import aigpu_ccl.sparse as sp
import aigpu_ccl.training as tr
from elastic_case import Elastic
from managed_case import equal, schema


class Migration(Elastic):
    def initialize(self, plan, members, groups, values):
        inputs = self.distribute_at(plan.layout.placement, values, members)
        return self.on(members, lambda i, w: plan.initialize(groups[i], inputs[w], self.leases[w]))

    def migrate(self, plan, steps):
        def run(i):
            member = plan.bridge.member(i)
            source = None if member.joining else steps[member.source].state
            lease = None if member.leaving else self.leases[i]
            budget = m.Budget(arrays=max(1, plan.arrays(i)))
            return plan.run(self.groups[i], source, lease, budget=budget, call=c.Call(511))
        results = self.run_ranks(run)
        self.check(plan.schedule, results, 511)
        states = []
        for i, worker in enumerate(plan.bridge.after):
            with copy(results[worker]) as kept:
                state = self.own(kept.output.retain())
            states.append(state)
            self.assertEqual(state.layout, plan.after.layout)
            self.assertEqual(state.rank, i)
            self.assertEqual(state.identity, states[0].identity)
            self.assertFalse(state.closed)
        for i, item in enumerate(results):
            item.close()
            if item.member.leaving:
                self.assertEqual(plan.storage(i), 0)
        return states

    def dense_step(self, plan, members, groups, states, scale):
        def train(i, w):
            fields = {name: np.full(spec.shape, scale, "f4")
                      for name, spec in plan.gradient(i).layouts.items()}
            with plan.gradient(i).upload(self.leases[w], fields) as gradients:
                return plan.step(groups[i], states[i], gradients, self.leases[w])
        return self.on(members, train)

    def test_dense_pending(self):
        self.start(4)
        bridge = e.Bridge((2, 0), (3, 2, 1))
        values = {"x": np.arange(35, dtype="f4").reshape(5, 7) / 8,
                  "bias": np.array(2.5, dtype="f2")}
        first = m.Placement.partition(schema(values), 2)
        last = m.Placement.partition(schema(values), 3, {"x": 1}, root=2)
        groups = {"x": tr.Parameters(tr.AdamW(amsgrad=True), .01),
                  "bias": tr.Parameters(tr.SGD(.5, nesterov=True), .25)}
        options = dict(accumulation=2, scale=tr.Scale(4, 1, 8, 2), ema=.75)
        src = tr.Optimizer(first, groups, **options)
        dst = tr.Optimizer(last, groups, **options)
        handoff = e.Migration(src, dst, bridge, limits=e.Limits(window=53))
        old = self.team(bridge.before)
        new = self.team(bridge.after)
        steps = self.initialize(src, bridge.before, old, values)
        for factor in (1, 2, 4):
            steps = self.dense_step(src, bridge.before, old, [x.state for x in steps], factor)
        self.assertEqual(steps[0].clock.pending, 1)
        self.assertEqual(steps[0].clock.growth, 1)
        states = self.migrate(handoff, steps)
        expected = self.dense_step(src, bridge.before, old, [x.state for x in steps], 1)
        for rank, worker in enumerate(bridge.after):
            self.assertEqual(states[rank].clock, steps[0].clock)
            self.assertEqual(handoff.storage(worker), dst.storage(rank).slots_storage)
            self.assertNotEqual(states[rank].identity, steps[0].state.identity)
        evaluation = self.on(bridge.after, lambda i, w: dst.evaluate(
            new[i], states[i], self.leases[w]))
        for result in evaluation:
            equal(result.weights.arrays(), steps[0].weights.arrays())
        actual = self.dense_step(dst, bridge.after, new, states, 1)
        for result in actual:
            self.assertEqual(result.clock, expected[0].clock)
            self.assertEqual(result.clock.updates, 2)
            self.assertEqual(result.clock.scale, 8)
            equal(result.weights.arrays(), expected[0].weights.arrays())
        restored = self.migrate(e.Migration(dst, src, bridge.reverse()), actual)
        for i, result in enumerate(restored):
            self.assertEqual(result.identity, expected[i].state.identity)
            for field, slots in result.inspect().items():
                equal(slots, expected[i].state.inspect()[field])

    def sparse_step(self, plan, members, groups, states, rows):
        def train(i, w):
            ids = np.array(rows if i == 0 else [], "i4")
            result = plan.lookup(groups[i], states[i], ids)
            gradient = np.arange(1, result.output.size + 1, dtype="f4").reshape(result.output.shape)
            return plan.step(groups[i], states[i], result, gradient, self.leases[w])
        return self.on(members, train)

    def test_sparse_disjoint(self):
        self.start(5)
        bridge = e.Bridge((4, 1, 3), (2, 0))
        old = self.team(bridge.before)
        new = self.team(bridge.after)
        table = emb.Table.split((0, 4, 7), 3, dtype="f2")
        target = emb.Table.split((5, 6), 3, dtype="f2").permute([1, 0])
        for method in (sp.AdaGrad(initial=.25), sp.FTRL(), sp.AdamW(amsgrad=True)):
            with self.subTest(method=method):
                policy = sp.Policy(method, .125)
                src = sp.Optimizer(table, policy, padding=2)
                dst = sp.Optimizer(target, policy, padding=2)
                migration = e.Migration(src, dst, bridge, limits=e.Limits(window=47))
                array = np.zeros((11, 3), "f2")
                if not isinstance(method, sp.FTRL):
                    array[:] = np.arange(33).reshape(11, 3) / 16
                initial = self.initialize(src, bridge.before, old, {table.name: array})
                first = self.sparse_step(src, bridge.before, old, [s.state for s in initial],
                                         [2, 0, 3, 3, 5, 7, 10])
                self.assertEqual(first[0].observation.touched, 5)
                states = self.migrate(migration, first)
                for rank, worker in enumerate(bridge.after):
                    current = states[rank]
                    self.assertEqual(migration.storage(worker), dst.storage(rank).output_storage)
                    self.assertEqual(current.updates, 1)
                    with current.model() as model:
                        expected = {table.name: current.inspect()["master"].astype("f2")}
                        equal(model.arrays(), expected)
                rows = [4, 4, 10, 7, 1, 0]
                reference = self.sparse_step(src, bridge.before, old, [s.state for s in first], rows)
                trained = self.sparse_step(dst, bridge.after, new, states, rows)
                back = self.migrate(e.Migration(dst, src, bridge.reverse()), trained)
                self.assertFalse(back[0].inspect())
                for original, recovered in zip(reference, back):
                    self.assertEqual(recovered.identity, original.state.identity)
                    self.assertEqual(recovered.updates, 2)
                    equal(recovered.inspect(), original.state.inspect())

    def test_local_optimized(self):
        self.start()
        before = emb.Table.split((3, 7, 1), 2)
        after = before.permute((0, 2, 1))
        first, last = sp.Optimizer(before), sp.Optimizer(after)
        move = e.Migration.optimized(first, last, allowed={0: [0], 1: [2]})
        self.assertEqual(move.bridge.after, (0, 2, 1))
        self.assertEqual(move.schedule.transferred, 0)
        data = {before.name: np.arange(22, dtype="f4").reshape(11, 2)}
        inputs = self.initialize(first, move.bridge.before, self.groups, data)
        states = self.migrate(move, inputs)
        for rank, current in enumerate(states):
            previous = inputs[move.bridge.after[rank]].state
            equal(current.inspect(), previous.inspect())
            previous.close()
            with current.model() as model:
                equal(model.arrays(), after.local(rank).extract(data))

    def test_heterogeneous_lineage(self):
        self.start()
        values = {"a": np.arange(8, dtype="f4")}
        placement = m.Placement.partition(schema(values), self.size)
        first = tr.Optimizer(placement)
        other = tr.Optimizer(placement.permute([2, 1, 0]))
        plan = e.Migration(first, other)
        previous = self.initialize(first, range(self.size), self.groups, values)
        second = self.dense_step(first, range(self.size), self.groups,
                                 [x.state for x in previous], 1)
        mixed = [previous[0].state, second[1].state, second[2].state]
        errors = self.reject(lambda i: plan.run(self.groups[i], mixed[i], self.leases[i]),
                             (ValueError,))
        self.assertTrue(any("history" in str(error) for error in errors))
        for prior in mixed:
            self.assertTrue(prior.inspect())

    def test_exhausted_memory_budget(self):
        self.start(2)
        data = {"a": np.ones((7, 3), dtype="f4")}
        plan = tr.Optimizer(m.Placement.partition(schema(data), 2))
        local = self.initialize(plan, range(2), self.groups, data)
        move = e.Migration(plan, plan)
        self.reject(lambda i: move.run(self.groups[i], local[i].state, self.leases[i],
                                       budget=m.Budget(arrays=move.arrays(i) - int(i == 1))),
                    (ValueError,))

    def test_invalid_optimizers(self):
        table = emb.Table.balanced(6, 2, 2)
        first = sp.Optimizer(table)
        with self.assertRaises(TypeError):
            e.Migration(first, tr.Optimizer(table.placement))
        with self.assertRaises(TypeError):
            e.Migration(first, table)
        with self.assertRaisesRegex(ValueError, "rules"):
            e.Migration(first, sp.Optimizer(table, padding=1))
        with self.assertRaisesRegex(ValueError, "rules"):
            e.Migration(first, sp.Optimizer(table, sp.Policy(rate=.2)))
        with self.assertRaisesRegex(ValueError, "rules"):
            e.Migration(tr.Optimizer(table.placement), tr.Optimizer(table.placement, accumulation=3))
