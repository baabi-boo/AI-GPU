# SPDX-License-Identifier: Apache-2.0
"""Bounded path search and independent materialized SSA accounting."""

from dataclasses import replace
from itertools import permutations
import unittest

from aigpu_cc import Builder, InvalidIR
from aigpu_cc.passes import einsum as es
from test_einsum import example
from test_einsum_simx import examples


def trees(ordered):
    if len(ordered) == 1:
        yield ordered[0]
        return
    for index in range(1, len(ordered)):
        for first in trees(ordered[:index]):
            for second in trees(ordered[index:]):
                yield first, second


def objectives(cost):
    return cost.flops, cost.traffic, cost.peak


def by_enumeration(equation):
    """Exhaust every parenthesization of every permutation, then retain undominated triples."""
    prices = set()
    for order in permutations(range(len(equation.terms))):
        for path in trees(order):
            fixed = es.Plan(equation, path=path)
            if fixed.winner.path != path:
                raise AssertionError("explicit path was changed")
            prices.add(objectives(es.accounting(fixed.graph())))

    def strict(a, b):
        return a != b and all(x <= y for x, y in zip(a, b))

    return {trial for trial in prices if not any(strict(other, trial) for other in prices)}


class Search(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.eq, _ = list(examples())[1]

    def test_exhaustive_orientations(self):
        cases = (
            self.eq,
            example("ab,bc,cd,de->ae", (3, 8), (8, 4), (4, 7), (7, 1)),
            example("ijj,i,jm,mi->", (4, 2, 2), (1,), (2, 4), (4, 4)),
            example("...a,ib,cj,cd->...bd", (1, 3), (2, 4), (6, 5), (6, 5)),
        )
        for equation in cases:
            with self.subTest(eq=equation.expression):
                plan = es.Plan(equation)
                actual = {objectives(step.cost) for step in plan.frontier}
                self.assertEqual(len(plan.frontier), len(actual))
                self.assertEqual(actual, by_enumeration(equation))
                self.assertEqual(plan.stats["subsets"], 15)
                self.assertEqual(plan.stats["splits"], 50)

    def test_path_tradeoff(self):
        plan = es.Plan(self.eq)
        compute, storage = plan.frontier
        self.assertLess(compute.cost.flops, storage.cost.flops)
        self.assertGreater(compute.cost.peak, storage.cost.peak)
        self.assertGreater(compute.cost.traffic, storage.cost.traffic)
        for objective in ("traffic", "peak"):
            alternative = es.Plan(self.eq, es.Policy(objective=objective))
            self.assertEqual(alternative.winner, storage)
            self.assertEqual(alternative.digest(), plan.digest(1))
        chosen = es.Plan(self.eq, es.Policy(limits=es.Limits(peak=storage.cost.peak)))
        self.assertEqual(chosen.winner, storage)
        self.assertGreater(chosen.stats["rejected"], 0)
        with self.assertRaisesRegex(es.Infeasible, "no feasible tree"):
            es.Plan(self.eq, es.Policy(limits=es.Limits(peak=storage.cost.peak-1)))

    def test_exact_search_limits(self):
        plan = es.Plan(self.eq)
        values = {k: plan.stats[k] for k in ("states", "trials", "comparisons", "splits")}
        policy = es.Policy(limits=es.Limits(**values))
        self.assertEqual(plan.winner, es.Plan(self.eq, policy).winner)
        for key, value in values.items():
            with self.subTest(key=key), self.assertRaisesRegex(es.SearchExhausted, key):
                es.Plan(self.eq, replace(policy, limits=es.Limits(**{key: value-1})))

    def test_pinned_boundaries(self):
        winner = es.Plan(self.eq).winner
        price = winner.cost
        for key in ("largest", "peak", "traffic", "flops"):
            exact = es.Policy(limits=es.Limits(**{key: getattr(price, key)}))
            pin = es.Plan(self.eq, exact, path=winner.path)
            self.assertEqual(pin.winner.cost, price)
            with self.assertRaisesRegex(es.Infeasible, key):
                tight = es.Policy(limits=es.Limits(**{key: getattr(price, key)-1}))
                es.Plan(self.eq, tight, path=winner.path)

    def test_rank_failure_avoided(self):
        eq = example("abcdefgh,ijklmnop,abcdefgi,hjklmnop->", *((1,)*8,)*4)
        bad = ((0, 1), (2, 3))
        with self.assertRaisesRegex(es.Infeasible, "16 axes"):
            es.Plan(eq, path=bad)
        plan = es.Plan(eq)
        self.assertGreater(plan.stats["failed_shapes"], 0)
        self.assertEqual(plan.winner.recipe.output, eq.output)

    def test_search_strategy_and_validation(self):
        eq = example(",".join(["x"]*11), *((2,),)*11)
        with self.assertRaisesRegex(es.SearchExhausted, "splits"):
            es.Plan(eq)
        greedy = es.Plan(eq, es.Policy(strategy="greedy"))
        self.assertEqual(len(greedy.frontier), 1)
        self.assertEqual(greedy.winner.cost, es.accounting(greedy.graph()))
        self.assertEqual(greedy.digest(), es.Plan(eq, path=greedy.winner.path).digest())
        for path in ((0, 1), (0, 0), (3, 4), (True, 1), (1, 2, 3), (), -1, 0):
            with self.subTest(path=path), self.assertRaises(InvalidIR):
                es.Plan(self.eq, path=path)
        cyclic = [1]
        cyclic.append(cyclic)
        with self.assertRaises(InvalidIR):
            es.Plan(self.eq, path=cyclic)
        for bad in ({"strategy": "unbounded"}, {"objective": 0}, {"precision": "u8"}, {"limits": {}}):
            with self.assertRaises(InvalidIR):
                es.Policy(**bad)
        for bad in ({"traffic": 0}, {"peak": False}, {"comparisons": 1 << 30}):
            with self.assertRaises(InvalidIR):
                es.Limits(**bad)

    def test_accounting_rejections(self):
        b = Builder()
        x = b.input("x", (1, 2))
        y = b.op("neg", x)
        with self.assertRaises(InvalidIR):
            es.accounting(b.finish(x, y))
        with self.assertRaisesRegex(InvalidIR, "cannot charge"):
            es.accounting(b.finish(y))
        plan = es.Plan(self.eq)
        for choice in (True, -1, len(plan.frontier)):
            with self.assertRaises(InvalidIR):
                plan.graph(choice=choice)
        with self.assertRaises(InvalidIR):
            plan.graph(names=plan.names[:-1])
        with self.assertRaises(InvalidIR):
            plan.graph(names=["x"]*4)
