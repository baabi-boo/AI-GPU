# SPDX-License-Identifier: Apache-2.0
"""Validate grouped packing choices against independent exhaustive search."""

from dataclasses import replace
from fractions import Fraction
from itertools import combinations
import math
from random import Random
import unittest

from aigpu_serve.errors import InvalidRequest, ResourceLimit
from aigpu_serve.quantize.frontier import Option, SearchLimits, frontier


def enumerate_choices(items, count):
    ordered = sorted(items, key=lambda item: item.name)
    required = {index for index, item in enumerate(ordered) if item.required}
    valid = {}
    for size in range(count + 1):
        for picked in combinations(range(len(ordered)), size):
            if not required.issubset(picked):
                continue
            cost = sum(Fraction.from_float(ordered[index].penalty) for index in picked)
            saving = sum(ordered[index].saved_bytes for index in picked)
            rank = (cost, -saving, size, sum(2 ** index for index in picked))
            valid[rank] = tuple(ordered[index].name for index in picked)
    return sorted(valid.items())


class Planner(unittest.TestCase):
    def verify(self, items, count):
        expected = enumerate_choices(items, count)
        curve = frontier(items, max_count=count)
        actual = list(curve.solutions())
        self.assertEqual(len(actual), len(curve))
        useful = []
        for (cost, minus, _, _), names in expected:
            if not useful or -minus > useful[-1][0]:
                useful.append((-minus, float(cost), names))
        self.assertEqual([(point.saved_bytes, point.penalty, point.names) for point in actual], useful)
        self.assertEqual(curve.max_savings, useful[-1][0])
        for need in range(0, curve.max_savings + 1):
            point = curve.choose(need)
            answer = next((n, float(c), keys) for n, c, keys in useful if n >= need)
            self.assertEqual((point.saved_bytes, point.penalty, point.names), answer)
        with self.assertRaises(ResourceLimit):
            curve.choose(curve.max_savings + 1)

    def test_random_small_tables(self):
        rng = Random(3021)
        for _ in range(100):
            items = []
            for index in range(rng.randrange(10)):
                items.append(Option(str(index), rng.randrange(1, 11), rng.choice((0., .25, .5, .75, 1., 3.)),
                                    rng.randrange(10) == 0))
            rng.shuffle(items)
            self.verify(items, rng.randint(sum(item.required for item in items), len(items)))

    def test_cheapest_ratio_is_suboptimal(self):
        items = (Option("a", 7, 1.45), Option("b", 5, 1.2), Option("c", 4, 1.))
        self.verify(items, 3)
        self.assertEqual(frontier(items).choose(9).names, ("b", "c"))

    def test_cardinality_changes_early_dominance(self):
        items = (Option("a", 11, 8.), Option("b", 6, 2.), Option("c", 6, 2.), Option("d", 5, 3.))
        self.verify(items, 2)
        chosen = frontier(items, max_count=2).choose(16)
        self.assertEqual((chosen.saved_bytes, chosen.names), (17, ("a", "b")))

    def test_costs_preserve_small_ordering(self):
        items = [Option("a", 11, 2. ** 90, True), Option("b", 4, .1), Option("c", 5, .11)]
        self.verify(items, 2)
        self.assertEqual(frontier(items, max_count=2).choose(15).names, ("a", "b"))
        epsilon = math.nextafter(0., 1.)
        tiny = [Option("a", 4, epsilon), Option("b", 5, 2 * epsilon)]
        self.verify(tiny, 2)

    def test_lexicographic_name_order_and_feasible_counts(self):
        items = [Option(name, 5, 1) for name in ("z", "b", "a", "c")]
        items.append(Option("d", 1, 0, required=True))
        self.verify(items, 3)
        self.assertEqual(frontier(reversed(items), max_count=3).choose(11).names, ("a", "b", "d"))
        with self.assertRaises(ResourceLimit):
            frontier(items, max_count=0)

    def test_equal_sizes_and_masks(self):
        items = [Option(f"p{i:04d}", 32, float(i + 1)) for i in range(4096)]
        result = frontier(reversed(items))
        self.assertEqual(len(result), 4097)
        self.assertEqual(result.transitions, 4097)
        self.assertEqual(result.choose(64).names, ("p0000", "p0001"))
        self.assertEqual(result.choose(32 * 4000).penalty, sum(range(1, 4001)))
        with self.assertRaises(ResourceLimit):
            frontier(items, limits=SearchLimits(mask_bytes=512))

    def test_resource_exhaustion_is_not_approximation(self):
        items = [Option(str(n), n, n) for n in (2, 3, 4, 7)]
        default = SearchLimits()
        for overrides in ({"states": 3}, {"transitions": 2}, {"items": 2}, {"mask_bytes": 3}):
            with self.assertRaises(ResourceLimit):
                frontier(items, limits=replace(default, **overrides))
        for invalid in (None, ["x"], items * 2):
            with self.assertRaises(InvalidRequest):
                frontier(invalid)
        for cost in (-1, math.nan, math.inf, False):
            with self.assertRaises(InvalidRequest):
                Option("query", 1, cost)
        with self.assertRaises(InvalidRequest):
            frontier([Option("a", 1, 1.e308), Option("b", 1, 1.e308)])
        with self.assertRaises(InvalidRequest):
            frontier(items).choose(False)
