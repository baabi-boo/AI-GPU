# SPDX-License-Identifier: Apache-2.0
"""Adaptive row balancing against exhaustive rational optima and native counter profiles."""

from fractions import Fraction
from itertools import combinations_with_replacement
import random
import unittest

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.elastic as e
import aigpu_ccl.embedding as emb
import aigpu_ccl.managed as m
import aigpu_ccl.sparse as sp
from managed_case import Case, equal


def exhaustive(prior, profile, workers, base, cost):
    old = {p: prior.optimizer.table.interval(i) for i, p in enumerate(prior.workers)}
    results = []
    n = len(profile.counts)
    bounds = profile.edges
    for indices in combinations_with_replacement(range(n + 1), len(workers) - 1):
        positions = (0, *indices, n)
        times = []
        retained = 0
        for start, stop, worker in zip(positions, positions[1:], workers):
            first, last = bounds[start], bounds[stop]
            rows = last - first
            if rows > worker.capacity:
                break
            work = rows * base + cost * sum(profile.counts[start:stop])
            times.append(Fraction(work, worker.rate))
            a, b = old.get(worker.physical, (0, 0))
            retained += len(set(range(a, b)).intersection(range(first, last)))
        else:
            results.append((max(times), -retained))
    return min(results) if results else None


def cohort(lengths, workers):
    table = emb.Table.split(lengths, 3, dtype="f2", name="tokens")
    return e.Cohort(sp.Optimizer(table, sp.Policy(sp.AdaGrad(), .125), padding=0), workers)


class Balance(unittest.TestCase):
    def test_counts(self):
        sample = e.Profile(7, (1, 2, 3, 4, 5, 6, 7))
        short = sample.coarsen(3)
        self.assertEqual(short.edges, (0, 3, 6, 7))
        self.assertEqual(short.counts, (6, 15, 7))
        self.assertEqual(short.total, sample.total)
        self.assertEqual(short.combine(short).counts, (12, 30, 14))
        self.assertEqual(sample.coarsen(9), e.Profile(7, (28,), 9))
        self.assertEqual(e.Profile(2, [2**64 + 4], 2).total, 2**64 + 4)
        with self.assertRaises(ValueError):
            sample.combine(short)
        with self.assertRaises(ValueError):
            sample.coarsen(0)
        with self.assertRaises(ValueError):
            e.Profile(7, [1] * 6)
        with self.assertRaises(ValueError):
            e.Profile(1, [2**64])
        with self.assertRaises(ValueError):
            e.Profile(1 << 19, [])
        with self.assertRaises(ValueError):
            e.Profile(2, [2**65], 2)

    def test_balancing_without_movement(self):
        old = cohort((2, 0, 5), (1, 2, 0))
        workers = [e.Worker(i, 7) for i in old.workers]
        balance = e.Balance(old, e.Profile(7, [0]*7), workers, row_cost=0)
        self.assertEqual(balance.peak, 0)
        self.assertEqual(balance.retained, 7)
        self.assertEqual(balance.moved, 0)
        self.assertEqual(balance.transition().migration.schedule.transferred, 0)
        self.assertEqual(balance.after.optimizer.layout.padding, 0)
        self.assertEqual(balance.after.optimizer.table, old.optimizer.table)

    def test_exact_fractional_speed(self):
        old = cohort((2,), (0,))
        workers = [e.Worker(1, 2, 1000000), e.Worker(2, 2, 1000001)]
        balance = e.Balance(old, e.Profile(2, [2**64-1, 1]), workers, row_cost=0)
        self.assertEqual(balance.assignments[1].rows, 2)
        self.assertEqual(balance.peak, Fraction(2**64, 1000001))

    def test_brute_force(self):
        rng = random.Random(81162)
        for trial in range(160):
            rows, quantum = rng.randint(1, 15), rng.randint(1, 4)
            count = (rows + quantum - 1) // quantum
            profile = e.Profile(rows, [rng.randrange(21) for _ in range(count)], quantum)
            split = rng.randint(0, rows)
            old = cohort((split, rows - split), rng.sample(range(4), 2))
            order = rng.sample(range(5), rng.randint(1, 5))
            workers = [e.Worker(i, rng.randint(0, rows), rng.randint(1, 50)) for i in order]
            base, cost = rng.randint(0, 4), rng.randint(0, 7)
            cost = cost or (0 if base else 1)
            expected = exhaustive(old, profile, workers, base, cost)
            if expected is None:
                with self.assertRaisesRegex(ValueError, "capacities"):
                    e.Balance(old, profile, workers, row_cost=base, visit_cost=cost)
            else:
                result = e.Balance(old, profile, workers, row_cost=base, visit_cost=cost)
                self.assertEqual((result.peak, -result.retained), expected, trial)
                self.assertEqual(result.after.workers, tuple(order))
                self.assertEqual(sum(x.visits for x in result.assignments), profile.total)
                self.assertEqual(sum(x.rows for x in result.assignments), rows)
                self.assertTrue(all(x.rows <= x.worker.capacity for x in result.assignments))
                for i, part in enumerate(result.assignments):
                    self.assertEqual((part.first, part.end), result.after.optimizer.table.interval(i))

    def test_invalid(self):
        source = cohort((3, 1), (0, 1))
        item = e.Worker(1, 4)
        profile = e.Profile(4, (3, 2), 2)
        with self.assertRaises(ValueError):
            e.Balance(source, profile, [item], row_cost=0, visit_cost=0)
        with self.assertRaises(ValueError):
            e.Balance(source, profile, [item], cells=2)
        with self.assertRaises(ValueError):
            e.Balance(source, profile, [item, item])
        with self.assertRaises(ValueError):
            e.Balance(source, e.Profile(3, [0]*3), [item])
        with self.assertRaises(ValueError):
            e.Worker(1, 4, 0)
        with self.assertRaises(ValueError):
            e.Balance(source, profile, [e.Worker(1, 1), e.Worker(2, 3)])


class Observe(Case):
    def prepare(self):
        self.start(4)
        self.team = cohort((4, 0, 5), (1, 3, 2))
        self.runs = self.run_ranks(lambda i: e.Run(self.groups[i], self.team, 500))
        self.opt = self.team.optimizer
        values = {"tokens": np.zeros((9, 3), dtype="f2")}
        def initialize(i):
            run = self.runs[i]
            if run.group is not None:
                local = self.opt.table.local(run.rank)
                with local.upload(self.leases[i], local.extract(values)) as inp:
                    with self.opt.initialize(run.group, inp, self.leases[i]) as step:
                        return step.state.retain()
            return None
        self.initial = self.run_ranks(initialize)

    def step(self, states, rows):
        def train(i):
            run = self.runs[i]
            if run.group is None:
                return None
            ids = np.array(rows[run.rank::3], dtype="i4")
            forward = self.opt.lookup(run.group, states[i], ids)
            seed = np.ones_like(forward.output)
            with self.opt.step(run.group, states[i], forward, seed, self.leases[i]) as result:
                return result.state.retain()
        return self.run_ranks(train)

    def sample(self, states, before, width, counts):
        results = self.run_ranks(lambda i: e.observe(
            self.groups[i], self.team, states[i], prior=before[i] if before else None,
            quantum=width, call=c.Call(937)))
        for i, result in enumerate(results):
            self.receipt(result.receipt, i, 937)
            self.assertEqual(result.profile, e.Profile(9, counts, width))
            self.assertEqual(result.identity, states[1].identity)
            self.assertEqual(result.previous, before[1].identity if before else None)
            self.assertEqual(result.end, states[1].updates)
            self.assertEqual(result.begin, before[1].updates if before else 0)
            self.assertIn("all_gather", [item.kind for item in result.receipt.stages])
        return results[0].profile

    def test_adaptive_step(self):
        self.prepare()
        first = self.step(self.initial, [0, 1, 1, 2, 3, 4, 7, 7])
        second = self.step(first, [2, 1, 2, 2, 3, 4, 6, 7, 8])
        last = self.step(second, [1, 4, 6, 7, 0, 2])
        self.sample(last, first, 3, (4, 3, 5))
        profile = self.sample(last, None, 1, (0, 3, 3, 2, 3, 0, 2, 3, 1))
        self.sample(last, self.initial, 50, (17,))
        self.sample(last, last, 2, (0, 0, 0, 0, 0))
        resources = [e.Worker(0, 7, 3), e.Worker(3, 4, 2), e.Worker(2, 3)]
        plan = e.Balance(self.team, profile, resources, row_cost=1, visit_cost=3)
        move = plan.transition()
        results = self.run_ranks(lambda i: self.runs[i].advance(
            move, last[i], self.leases[i] if i in plan.after.workers else None))
        self.team = plan.after
        moved = [change.state for change in results]
        samples = self.run_ranks(lambda i: e.observe(self.groups[i], self.team, moved[i]))
        for item in samples:
            self.assertEqual(item.profile, profile)
        for i in self.team.workers:
            self.assertEqual(moved[i].updates, 3)
            start, end = moved[i].interval
            if start < end:
                equal({"visits": moved[i].inspect()["visits"]},
                      {"visits": np.asarray(profile.counts[start:end], dtype="u8")})

    def test_reject_older_end(self):
        self.prepare()
        updated = self.step(self.initial, [1, 4, 5, 5])
        self.reject(lambda i: e.observe(self.groups[i], self.team, self.initial[i],
                                        prior=updated[i]), (ValueError,))

    def test_equal_step_different_history(self):
        self.prepare()
        first = self.step(self.initial, [1, 4])
        second = self.step(self.initial, [1, 4, 4])
        self.reject(lambda i: e.observe(self.groups[i], self.team, first[i],
                                        prior=second[i]), (ValueError,))

    def test_reject_mixed_baselines(self):
        self.prepare()
        self.reject(lambda i: e.observe(self.groups[i], self.team, self.initial[i],
                                        prior=self.initial[i] if i == 2 else None), (ValueError,))

    def test_reject_mixed_positions(self):
        self.prepare()
        updated = self.step(self.initial, [1, 4, 5])
        self.reject(lambda i: e.observe(self.groups[i], self.team,
                                        updated[i] if i == 2 else self.initial[i]), (ValueError,))

    def test_reject_budget(self):
        self.prepare()
        self.reject(lambda i: e.observe(self.groups[i], self.team, self.initial[i],
                                        budget=m.Budget(arrays=1)), (ValueError,))
