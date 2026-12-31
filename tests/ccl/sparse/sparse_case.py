# SPDX-License-Identifier: Apache-2.0
"""Real sessions and software-board allocations, with test-only global reconstruction."""

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.embedding as emb
import aigpu_ccl.sparse as sp
import aigpu_drm.store as st
from managed_case import Case


class Sparse(Case):
    def begin(self, method=sp.AdaGrad(), *, table=None, data=None, bits=False, padding=0, **kwargs):
        if table is None:
            table = emb.Table.split((4, 0, 5), 3, name="words").permute((2, 1, 0))
        self.plan = sp.Optimizer(table, sp.Policy(method, **kwargs), padding=padding)
        self.start(table.size)
        if data is None:
            data = np.arange(table.rows * table.width, dtype="i4").reshape(table.rows, -1)
            data = ((data - 11) / 16).astype(table.scalar.dtype)
        self.data = data
        self.inputs = self.distribute(table.placement, {table.name: data}, bits=bits)
        self.store = st.Store.create(self.runtime, self.path / "history")
        results = self.run_ranks(lambda i: self.plan.initialize(
            self.groups[i], self.inputs[i], self.leases[i], versions=self.inputs[i].versions(),
            call=c.Call(17)))
        self.check(results, "initialized", 17)
        return results

    def check(self, results, status, tag):
        for rank, item in enumerate(results):
            self.assertEqual(item.observation, results[0].observation)
            self.assertEqual(item.observation.status, status)
            self.assertEqual(item.state.identity, results[0].state.identity)
            self.assertEqual(item.state.rank, rank)
            self.assertEqual(item.state.updates, item.observation.after)
            self.assertEqual(item.state.interval, self.plan.table.interval(rank))
            self.receipt(item.receipt, rank, tag)
            self.boards[rank].audit()

    def lookup(self, results, ids, *, offsets=None, weights=None, **kwargs):
        def get(i):
            index = np.asarray(ids[i], dtype="i8")
            bounds = None if offsets is None else np.asarray(offsets[i], dtype="u8")
            scales = None if weights is None else np.asarray(weights[i], dtype="f4")
            return self.plan.lookup(self.groups[i], results[i].state, index, offsets=bounds,
                                    weights=scales, call=c.Call(23), **kwargs)
        rows = self.run_ranks(get)
        for rank, item in enumerate(rows):
            self.assertEqual(item.tape.context, results[rank].state.identity)
            self.receipt(item.receipt, rank, 23)
        return rows

    def step(self, results, forward, upstream=None, *, status="updated"):
        if upstream is None:
            upstream = [np.ones_like(item.output) for item in forward]
        results = self.run_ranks(lambda i: self.plan.step(
            self.groups[i], results[i].state, forward[i], upstream[i], self.leases[i],
            call=c.Call(29)))
        self.check(results, status, 29)
        return results

    def many(self, results, pairs, average=True, status="updated"):
        def step(i):
            inputs = [(forward[i].tape, seed[i]) for forward, seed in pairs]
            return self.plan.step_many(self.groups[i], results[i].state, inputs, self.leases[i],
                                       call=c.Call(31), average=average)
        output = self.run_ranks(step)
        self.check(output, status, 31)
        return output

    def fields(self, results):
        table = self.plan.table
        owner = [item.state.inspect() for item in results]
        return {name: np.concatenate([owner[i][name] for i in table.owners])
                for name in owner[table.owners[0]]}

    def model(self, results, *, bits=False):
        table = self.plan.table
        weights = []
        for rank in table.owners:
            with results[rank].state.model() as shard:
                weights.append(shard.arrays(bits=bits)[table.name])
        return np.concatenate(weights)

    def save(self, results, *, label="", expected=0, root=0):
        def save(i):
            options = {"store": self.store, "scratch": self.leases[i]} if i == root else {}
            return self.plan.save(self.groups[i], results[i].state, expected=expected, root=root,
                                  label=label, **options)
        return self.run_ranks(save)

    def restore(self, i, *, root=0, **kwargs):
        return self.plan.restore(self.groups[i], self.leases[i], root=root,
                                 store=self.store if i == root else None, **kwargs)
