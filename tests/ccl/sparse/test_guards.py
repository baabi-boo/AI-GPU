# SPDX-License-Identifier: Apache-2.0
"""Reject state, phase and numerical contract conflicts without mutating prior states."""

import unittest

import numpy as np

import aigpu_ccl.embedding as emb
import aigpu_ccl.managed as m
import aigpu_ccl.sparse as sp
import aigpu_ccl.training as tr
from sparse_case import Sparse


class Policy(unittest.TestCase):
    def test_unsupported(self):
        table = emb.Table.split((3, 0), 2)
        for make in (lambda: sp.Policy(tr.LAMB()), lambda: sp.AdaGrad(initial=-1),
                     lambda: sp.Policy(sp.FTRL(), decay=.1), lambda: sp.FTRL(beta=0),
                     lambda: sp.Policy(sp.FTRL(), schedule=sp.Schedule(2)),
                     lambda: sp.Policy(sp.FTRL(), max_norm=1), lambda: sp.FTRL(l1=float("nan")),
                     lambda: sp.AdaGrad(initial=1e-100), lambda: sp.Policy(schedule="linear"),
                     lambda: sp.AdaGrad(rowwise=1), lambda: sp.Policy(clip=0),
                     lambda: sp.Optimizer(table, padding=3), lambda: sp.State()):
            with self.assertRaises((TypeError, ValueError)):
                make()

    def test_charges(self):
        table = emb.Table.split((0, 3, 0), 5)
        plan = sp.Optimizer(table)
        self.assertEqual(plan.storage(0).rows, 0)
        self.assertGreater(plan.storage(0).slots, 0)
        self.assertEqual(plan.storage(2).working, 0)
        self.assertEqual(plan.storage(1).weights, 60)
        self.assertEqual(plan.storage(1).slots, 60 + 48 + 12)
        self.assertEqual(plan.storage(1).proposal(0), 0)
        with self.assertRaises(ValueError):
            plan.storage(1).proposal(4)


class Guards(Sparse):
    def setup_lookup(self):
        self.original = self.begin(sp.SGD(), rate=.25)
        self.forward = self.lookup(self.original, [[3], [], [1]])
        self.seeds = [np.ones_like(item.output) for item in self.forward]

    def test_tape_stale(self):
        self.setup_lookup()
        newer = self.step(self.original, self.forward)
        self.reject(lambda i: self.plan.step(self.groups[i], newer[i].state, self.forward[i],
                                             self.seeds[i], self.leases[i]), (ValueError,))

    def test_mixed_history(self):
        self.setup_lookup()
        a = self.step(self.original, self.forward)
        b = self.step(self.original, self.forward, [-x for x in self.seeds])
        self.assertNotEqual(a[0].state.identity, b[0].state.identity)
        self.reject(lambda i: self.plan.lookup(self.groups[i], (a if i else b)[i].state,
                                               np.array([1])), (ValueError,))

    def test_foreign_owner(self):
        self.setup_lookup()
        self.reject(lambda i: self.plan.lookup(self.groups[i], self.original[0].state,
                                               np.array([1])), (ValueError,))

    def test_mixed_lookups(self):
        self.setup_lookup()
        second = self.lookup(self.original, [[3], [], [1]])
        self.reject(lambda i: self.plan.step(self.groups[i], self.original[i].state,
                                             (second if i else self.forward)[i], self.seeds[i],
                                             self.leases[i]), (ValueError,))

    def test_microbatch_disagreement(self):
        self.setup_lookup()
        self.reject(lambda i: self.plan.step_many(self.groups[i], self.original[i].state,
                                                  [(self.forward[i], self.seeds[i])] * (i + 1),
                                                  self.leases[i]), (ValueError,))

    def test_veto_does_not_mask_bad_input(self):
        self.setup_lookup()
        self.seeds[2].fill(np.nan)
        self.reject(lambda i: self.plan.step(self.groups[i], self.original[i].state,
                                             self.forward[i], self.seeds[i], self.leases[i]),
                    (ValueError,))

    def test_budget(self):
        self.setup_lookup()
        size = self.plan.storage(0).working
        self.reject(lambda i: self.plan.step(self.groups[i], self.original[i].state,
                                             self.forward[i], self.seeds[i], self.leases[i],
                                             budget=m.Budget(arrays=size)), (ValueError,))

    def test_closed_state(self):
        self.setup_lookup()
        self.original[1].close()
        self.reject(lambda i: self.plan.lookup(self.groups[i], self.original[i].state,
                                               np.array([1])), (RuntimeError,))

    def test_ftrl_warm_start(self):
        self.start(2)
        plan = sp.Optimizer(emb.Table.balanced(4, 2, self.size), sp.Policy(sp.FTRL()))
        source = self.distribute(plan.table.placement, {"embedding": np.ones((4, 2), "f4")})
        self.reject(lambda i: plan.initialize(self.groups[i], source[i], self.leases[i]),
                    (ValueError,))
