# SPDX-License-Identifier: Apache-2.0
"""Compare the dynamic program with all cuts and all permutations on tiny corpora."""

from dataclasses import asdict, replace
from fractions import Fraction
import random
import unittest

from aigpu_ccl import rankbench as b, ranker as r, rankplan as p

from exact_reference import Reference
from plan_case import ITEMS, DATA, POLICY, STUDY


def truth(advice, items, index, case):
    study = advice.baseline
    choice = advice.phases[index]
    policy = advice.policy
    workers = [p.Worker(o.capacity, o.rate) for o in choice.before.owners]
    reference = Reference(items, study, choice.first_update, index, workers, policy.weights)
    rows = study.model.rows
    grid = sorted(set(range(0, rows, choice.grain))
                  | {o.start for o in choice.before.owners}
                  | {o.stop for o in choice.before.owners})
    candidates = list(reference.enumerate(policy.reorder, grid))
    minimum = min(candidates)[0]
    allowance = minimum * Fraction(10000 + policy.slack_bps, 10000)
    best = min((remote, overlap) for cost, remote, overlap in candidates if cost <= allowance)
    case.assertEqual(choice.minimum, minimum)
    case.assertEqual(choice.allowance, allowance)
    case.assertEqual(choice.after.score[1:], best)
    case.assertLessEqual(choice.after.peak, allowance)
    case.assertIn(choice.after.score, candidates)
    for rank, source in enumerate(choice.sources):
        for key, amount in asdict(source).items():
            if key != "rank":
                case.assertEqual(reference.queries[rank][key], amount, (rank, key))
    for estimate in choice.before, choice.after:
        for owner in estimate.owners:
            peak, remote, overlap = reference.consider(owner.rank, owner.start, owner.stop)
            case.assertEqual(owner.ticks, peak)
            case.assertEqual(-owner.retained, overlap)
            ids = set(range(owner.start, owner.stop))
            accessible = reference.volume(ids, reference.valid)
            worst = min(reference.negatives, accessible)
            least = max(0, reference.negatives - (reference.targets - accessible))
            case.assertEqual(owner.negative_items, p.Range(least, worst))
            case.assertEqual(owner.training_pairs, accessible)
            case.assertEqual(owner.validation_pairs, reference.volume(ids, reference.held))
            case.assertEqual(owner.context_fetches + owner.positive_fetches,
                             reference.volume(ids, reference.fetches))
            case.assertEqual(owner.validation_fetches, reference.volume(ids, reference.seen))
            transferred = 0
            for route in estimate.routes:
                if route.owner != owner.rank:
                    continue
                for key in "context", "positive", "validation":
                    case.assertEqual(getattr(route, key), reference.route(route.source, ids, key))
                if route.source != owner.rank:
                    transferred += route.bytes
            case.assertEqual(transferred, remote)
    return len(candidates)


class Optimization(unittest.TestCase):
    def test_handpicked(self):
        advice = p.plan(STUDY, DATA, policy=POLICY, updates=10)
        for index in range(3):
            truth(advice, ITEMS, index, self)

    def test_randomized(self):
        rng = random.Random(7721)
        total = 0
        improved = switched = 0
        for i in range(48):
            rows = rng.randrange(3, 10)
            size = rng.randrange(1, 5)
            ids = list(range(rows))
            pad = None if i % 2 == 0 else ids.pop(rng.randrange(rows))
            minimum = rng.randint(1, 3)
            holdout = rng.randint(1, 2)
            items = [rng.choices(ids, k=minimum + holdout + rng.randint(1, 7))
                     for _ in range(3)]
            data = r.Sessions.from_sequences(items, rows, minimum=minimum, holdout=holdout)
            objective = r.Options(r.Context(rng.randint(minimum, 6), 1., bool(i % 3)),
                                  batch_size=rng.randint(1, 7), negatives=rng.randint(1, rows + 2),
                                  seed=(i * 39 << 36) if i % 3 else None)
            order = rng.sample(range(size), size)
            counts = [0] * size
            for _ in range(rows):
                counts[rng.randrange(size)] += 1
            phase = b.Phase(size, i % 6, counts, order)
            model = b.Model(rows, rng.randint(1, 7), rng.choice(("float16", "float32")),
                            padding=pad, minimum=minimum, holdout=holdout)
            study = b.Study(model, (phase,), objective, cutoffs=(1, rows))
            workers = tuple(p.Worker(min(rows, counts[order[rank]] + rng.randint(0, 4)),
                                     rng.choice((1, 2, 3, 5, 999983, 1000000))) for rank in range(size))
            prices = p.Weights(rng.randrange(4), rng.randrange(5), rng.randrange(6),
                               rng.randrange(4), rng.randint(1, 30))
            policy = p.Policy(grain=rng.randint(1, 4), workers=(workers,), weights=prices,
                              reorder=i % 3 != 1, slack_bps=rng.choice((0, 99, 2500, 10000)))
            with self.subTest(i=i):
                advice = p.plan(study, data, updates=2**32 + i, policy=policy)
                total += truth(advice, items, 0, self)
                decision, = advice.phases
                improved += decision.minimum < decision.before.peak
                switched += advice.proposed.phases[0].permutation != phase.permutation
        self.assertGreater(total, 1000)
        self.assertGreater(improved, 10)
        self.assertGreater(switched, 0)

    def test_full_rate_precision(self):
        study = replace(STUDY, phases=(b.Phase(3, 2),))
        policy = p.Policy(workers=((p.Worker(7, 1048575), p.Worker(7, 1048576),
                                    p.Worker(7, 1048574)),),
                          weights=p.Weights(1, 0, 0, 0, 0), reorder=True)
        for slack in (0, 1, 1666, 1667):
            advice = p.plan(study, DATA, policy=replace(policy, slack_bps=slack))
            truth(advice, ITEMS, 0, self)

    def test_tie_break(self):
        study = replace(STUDY, phases=(b.Phase(3, 1),))
        policy = p.Policy(weights=p.Weights(1, 0, 0, 0, 0), reorder=True)
        precise = p.plan(study, DATA, policy=policy)
        flexible = p.plan(study, DATA, policy=replace(policy, slack_bps=10000))
        selected = flexible.phases[0]
        self.assertEqual(selected.minimum, precise.phases[0].after.peak)
        self.assertLessEqual(selected.after.remote, precise.phases[0].after.remote)
        truth(flexible, ITEMS, 0, self)

    def test_fits_only_with_reordering(self):
        study = replace(STUDY, phases=(b.Phase(2, 1, lengths=(4, 13)),))
        # Grid {0,4,17}, rank 0 must own thirteen and rank 1 four.
        policy = p.Policy(grain=17, workers=((p.Worker(13), p.Worker(4)),))
        with self.assertRaisesRegex(ValueError, "finer bins"):
            p.plan(study, DATA, policy=policy)
        pick = p.plan(study, DATA, policy=replace(policy, reorder=True))
        self.assertFalse(pick.phases[0].before.fits)
        self.assertEqual(pick.proposed.phases[0].permutation, (1, 0))
        self.assertEqual(pick.proposed.phases[0].lengths, (4, 13))
        truth(pick, ITEMS, 0, self)

    def test_zeros(self):
        data = r.Sessions.from_sequences(((0, 1, 2),), 3)
        study = b.Study(b.Model(3, 1), (b.Phase(5, 0),), cutoffs=(1,))
        limits = p.Policy(reorder=True, slack_bps=45)
        advice = p.plan(study, data, updates=99, policy=limits)
        decision, = advice.phases
        self.assertEqual(sum(o.rows == 0 for o in decision.after.owners), 2)
        self.assertEqual(sum(s.holdout == 0 for s in decision.sources), 4)
        self.assertEqual(sum(o.occurrences.maximum for o in decision.after.owners), 0)
        truth(advice, ((0, 1, 2),), 0, self)
