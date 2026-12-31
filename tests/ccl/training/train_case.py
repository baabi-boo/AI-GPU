# SPDX-License-Identifier: Apache-2.0
"""Rank calls, dense inspection and exact receipts for synchronous optimization."""

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_ccl.training as tr
import aigpu_drm.store as st
from managed_case import Case, schema


class Train(Case):
    def open(self, arrays, groups=tr.Parameters(), *, size=3, placement=None, **options):
        self.start(size)
        placement = placement or m.Placement.partition(schema(arrays), size)
        self.plan = tr.Optimizer(placement, groups, **options)
        self.inputs = self.distribute(placement, arrays)
        self.store = st.Store.create(self.runtime, self.path / "history")
        self.initial = self.run_ranks(lambda i: self.plan.initialize(
            self.groups[i], self.inputs[i], self.leases[i], versions=self.inputs[i].versions(),
            call=c.Call(10)))
        self.checked(self.initial, "initialized", 10)
        return self.initial

    def checked(self, results, status, tag):
        first = results[0]
        self.assertEqual(first.observation.status, status)
        for i, output in enumerate(results):
            self.receipt(output.receipt, i, tag)
            self.assertEqual(output.state.rank, i)
            self.assertEqual(output.clock, output.observation.after)
            self.assertEqual(output.observation, first.observation)
            self.assertEqual(output.state.identity, first.state.identity)
            self.assertEqual(output.weights.local, self.plan.model(i))
            self.boards[i].audit()
        return first.observation

    def step(self, start, gradients, *, status="updated", tag=20):
        def run(i):
            local = self.plan.gradient(i)
            with local.upload(self.leases[i], gradients[i]) as source:
                return self.plan.step(self.groups[i], start[i].state, source, self.leases[i],
                                      versions=source.versions(), call=c.Call(tag))
        result = self.run_ranks(run)
        info = self.checked(result, status, tag)
        self.assertEqual(info.before, start[0].clock)
        self.assertEqual(info.after.attempts, info.before.attempts + 1)
        return result

    def inspect(self, results):
        collected = {}
        for i, output in enumerate(results):
            for name, fields in output.state.inspect().items():
                field = self.plan.placement[name]
                local = collected.setdefault(name, {})
                for role, value in fields.items():
                    array = local.setdefault(role, np.empty(field.shape, np.float32))
                    self.assertEqual(value.dtype, np.float32)
                    if field.single:
                        array[...] = value
                    else:
                        array[field.mapping.local(i).slices] = value
        return collected

    def save(self, results, *, expected=0, label="", root=1):
        def run(i):
            args = {}
            if i == root:
                args.update(store=self.store, scratch=self.leases[i])
            return self.plan.save(self.groups[i], results[i].state, expected=expected,
                                  generation=expected, label=label, root=root, **args)
        saved = self.run_ranks(run)
        for rank, ticket in enumerate(saved):
            self.assertEqual(ticket.token, m.Token.select(self.store.catalog()))
            self.receipt(ticket.receipt, rank, 0)
        return saved[0].token

    def restore(self, i, *, revision=0, root=0, **options):
        return self.plan.restore(self.groups[i], self.leases[i], revision=revision, root=root,
                                 store=self.store if i == root else None, **options)
