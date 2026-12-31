# SPDX-License-Identifier: Apache-2.0
"""Independent exhaustive checks of exact VXBIN selection and campaign admission."""

from dataclasses import replace
from fractions import Fraction
from itertools import product
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import InvalidIR
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_cc.passes import CapacityError
from aigpu_triton import tuning as t
from test_tuning import scalar_design


def digest(index):
    return f"{index:064x}"


def choice(i, image, nbytes, cost):
    return t.Choice(i, digest(image), nbytes, Fraction(cost))


def exhaustive(demands, storage):
    ordered = sorted(demands, key=lambda d: d.key)
    results = []
    for assignment in product(*(d.choices for d in ordered)):
        size = sum(dict((c.image_sha256, c.image_bytes) for c in assignment).values())
        if size <= storage:
            score = sum(c.cost * d.weight for c, d in zip(assignment, ordered, strict=True))
            results.append((score, size, tuple(c.index for c in assignment)))
    return min(results) if results else None


class Optimization(unittest.TestCase):
    def test_shared_image_nonlocal_optimum(self):
        # Reusing the slower 8-byte kernel twice fits. Committing to the
        # local 6-byte optimum first cannot fit the second dispatch.
        a = t.Demand(digest(1), 3, [choice(0, 5, 6, 1), choice(1, 4, 8, 2)])
        b = t.Demand(digest(2), 5, [choice(0, 6, 7, 1), choice(1, 4, 8, 3)])
        result = t.allocate((b, a), t.Storage(8))
        self.assertEqual(result.choices, (a.choice(1), b.choice(1)))
        self.assertEqual(result.images, {digest(4): 8})
        self.assertEqual(result.objective, 21)
        self.assertEqual(result.normalized, Fraction(21, 8))
        self.assertEqual(result.describe()["relative_to_unconstrained"],
                         {"numerator": 21, "denominator": 8})
        self.assertEqual(result.progress[-1].over_capacity, 3)
        self.assertEqual(result.progress[-1].retained, 1)
        unlimited = t.allocate([a, b], t.Storage(13))
        self.assertEqual(unlimited.used_bytes, 13)
        self.assertEqual(unlimited.objective, 8)
        self.assertEqual(unlimited.unconstrained, unlimited.objective)
        with self.assertRaises(CapacityError):
            t.allocate((a, b), t.Storage(7))
        intervals = list(t.breakpoints((b, a), t.Storage(18)))
        self.assertEqual([(item.first_byte, item.last_byte) for item in intervals], [(8, 12), (13, 18)])
        self.assertEqual(intervals[0].describe()["indices"], [1, 1])
        for item in intervals:
            for capacity in range(item.first_byte, item.last_byte+1):
                check = t.allocate((a, b), t.Storage(capacity))
                self.assertEqual(check.choices, item.choice.choices)
                self.assertEqual(check.objective, item.choice.objective)

    def test_gap_between_uses_and_same_cost_ties(self):
        a = t.Demand(digest(1), 3, [choice(7, 4, 8, 1), choice(5, 5, 6, 1), choice(1, 4, 8, 1)])
        b = t.Demand(digest(2), 4, [choice(4, 6, 1, 1)])
        c = t.Demand(digest(3), 2, [choice(9, 4, 8, 1), choice(8, 2, 9, 1)])
        answer = t.allocate((a, b, c), t.Storage(99))
        self.assertEqual(answer.used_bytes, 9)
        self.assertEqual(tuple(i.index for i in answer.choices), (1, 4, 9))
        self.assertGreater(answer.progress[0].discarded, 0)
        self.assertEqual(answer, t.allocate((c, b, a), t.Storage(99)))

    def test_exact_against_bruteforce(self):
        randomizer = random.Random(0xFEED2)
        for _ in range(220):
            available = randomizer.randint(1, 7)
            sizes = [randomizer.randint(1, 30) for _ in range(available)]
            demands = []
            for group in range(randomizer.randint(1, 5)):
                choices = []
                for number in range(randomizer.randint(1, 4)):
                    image = randomizer.randrange(available)
                    cost = Fraction(randomizer.randint(1, 100), randomizer.randint(1, 25))
                    choices.append(choice(number, image, sizes[image], cost))
                demands.append(t.Demand(digest(group), randomizer.randint(1, 7), choices))
            randomizer.shuffle(demands)
            limit = randomizer.randint(1, 90)
            expected = exhaustive(demands, limit)
            if expected is None:
                with self.assertRaises(CapacityError):
                    t.allocate(demands, t.Storage(limit))
            else:
                output = t.allocate(demands, t.Storage(limit))
                actual = output.objective, output.used_bytes, tuple(c.index for c in output.choices)
                self.assertEqual(actual, expected)
                self.assertLessEqual(output.unconstrained, output.objective)
                self.assertEqual(len(output.progress), len(demands))
                self.assertTrue(decode_json(encode_json(output.describe()))["entries"])

    def test_limits_and_malformed_inputs(self):
        one = choice(1, 4, 8, 1)
        another = choice(2, 5, 9, 1)
        demand = t.Demand(digest(1), 1, [one, another])
        with self.assertRaisesRegex(CapacityError, "state"):
            t.allocate([demand], t.Storage(30, max_states=1))
        with self.assertRaisesRegex(CapacityError, "transition"):
            t.allocate([demand], t.Storage(30, max_transitions=1))
        with self.assertRaisesRegex(InvalidIR, "duplicate"):
            t.allocate([demand, demand], t.Storage(30))
        with self.assertRaisesRegex(InvalidIR, "inconsistent"):
            other = replace(demand, key=digest(2), choices=[replace(one, image_bytes=7)])
            t.allocate([demand, other], t.Storage(30))
        with self.assertRaises(KeyError):
            demand.choice(0)
        for mutation in ({"cost": 1}, {"cost": Fraction(0)}, {"index": -1},
                         {"image_sha256": "ffff"}, {"image_bytes": 0}, {"cost": Fraction(1 << 240)}):
            with self.assertRaises(InvalidIR):
                replace(one, **mutation)
        for mutation in ({"key": 0}, {"choices": []}, {"choices": [one, one]},
                         {"choices": [1]}, {"weight": True}):
            with self.assertRaises(InvalidIR):
                replace(demand, **mutation)

    def test_objective_units(self):
        a = t.CaseStats.measure(0, 1, [2, 3], [8, 11])
        b = t.CaseStats.measure(1, 3, [4, 7], [20, 5])
        stats = t.Standing(1, (a, b), "cycles")
        self.assertEqual(t.case_cost(a, "balanced"), Fraction(95, 4))
        self.assertEqual(t.case_cost(a, "cycles"), Fraction(5, 2))
        self.assertEqual(t.case_cost(a, "tail"), 3)
        self.assertEqual(t.case_cost(a, "instructions"), Fraction(19, 2))
        self.assertEqual(t.average_cost(stats, "cycles"), Fraction(19, 4))
        self.assertEqual(t.average_cost(stats, "tail"), 6)
        with self.assertRaises(InvalidIR):
            t.case_cost(a, "unknown")


class Envelopes(unittest.TestCase):
    def test_constraints_and_frontier(self):
        x = t.Point(0, True, 3, "cycles", Fraction(5, 2), 20, 50, Fraction(21),
                    400, 100, 16, 17, 3, 1, 3, 200, 0.0, 0, 321)
        y = replace(x, index=1, average=Fraction(3), image_bytes=32)
        z = replace(x, index=2, average=Fraction(2), max_local=32)
        self.assertTrue(x.dominates(y))
        self.assertFalse(y.dominates(x))
        self.assertFalse(z.dominates(x))
        self.assertFalse(x.dominates(z))
        summary = t.Analysis(digest(1), "cycles", t.Envelope(), (y, z, x), (), ())
        self.assertEqual(summary.choose(), z)
        self.assertEqual(summary.frontier, (z, x))
        strict = replace(summary, envelope=t.Envelope(max_local=16, max_spread_ppm=50, max_image=17))
        self.assertEqual(strict.eligible, (x,))
        self.assertEqual(strict.frontier, (x,))
        self.assertEqual(strict.describe()["eligible"], [0])
        caps = t.Envelope(19, 15, 99, 16, 2, 4, 49)
        violations = caps.violations(replace(x, completed=False))
        self.assertEqual(set(violations), {
            "max_cycles", "max_local", "max_arena", "max_image", "max_stages", "min_repetitions",
            "max_spread_ppm", "eliminated",
        })
        with self.assertRaises(InvalidIR):
            x.dominates(replace(y, repetitions=2))
        with self.assertRaises(InvalidIR):
            x.dominates(replace(y, objective="tail"))
        with self.assertRaises(InvalidIR):
            t.Envelope(max_spread_ppm=-1)


class CampaignChecks(unittest.TestCase):
    def test_limits(self):
        first = scalar_design(size=15)
        second = scalar_design(size=28)

        def job(name, bound):
            case = t.Case.snapshot(bound.design, bound.arguments)
            return t.Job(name, t.Corpus(bound.design, [case]))

        small = job("small", first)
        large = job("large", second)
        campaign = t.Campaign([small, large], t.Storage(1 << 18))
        plan = campaign.plan()
        self.assertEqual(len(plan.selections), 2)
        totals = dict(plan.totals)
        self.assertEqual(totals["corpus_bytes"], small.corpus.nbytes + large.corpus.nbytes)
        self.assertEqual(campaign.digest(), plan.describe()["campaign_sha256"])
        self.assertEqual(len(plan.prepare()), 2)
        limits = t.Quota(**totals)
        self.assertEqual(replace(campaign, quota=limits).plan().totals, plan.totals)
        for name in ("device_work", "builds", "source_bytes", "corpus_bytes", "oracle_work"):
            with self.assertRaises(CapacityError):
                adjusted = replace(limits, **{name: totals[name] - 1})
                replace(campaign, quota=adjusted).plan()
        with self.assertRaisesRegex(InvalidIR, "duplicate"):
            replace(campaign, jobs=[small, small])
        with self.assertRaisesRegex(InvalidIR, "dispatch"):
            replace(campaign, jobs=[small, replace(small, name="same")])
        with self.assertRaisesRegex(InvalidIR, "measurements"):
            replace(small, envelope=t.Envelope(min_repetitions=4))
        with self.assertRaisesRegex(InvalidIR, "study"):
            t.CampaignResult.combine(plan, ())
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / "calibration"
            t.save_calibration(small.corpus, directory)
            with self.assertRaisesRegex(CapacityError, "remaining"):
                t.load_calibration(first.design, directory, max_bytes=1)
            with self.assertRaisesRegex(InvalidIR, "declaration"):
                t.Campaign.read(directory / "calibration.json")
