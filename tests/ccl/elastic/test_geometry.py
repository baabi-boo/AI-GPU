# SPDX-License-Identifier: Apache-2.0
"""Exhaustive matching references and integral window decomposition checks."""

from itertools import permutations
import random
import unittest

import numpy as np

import aigpu_ccl.elastic as e
import aigpu_ccl.managed as m
from aigpu_ccl.elastic import streams, windows


def placements(senders=2, receivers=3):
    source = m.Placement({
        "step": m.Field.owner((), "u8", senders),
        "value": m.Field.balanced((7, 13), "f4", senders),
    })
    target = m.Placement({
        "step": m.Field.owner((), "u8", receivers, receivers - 1),
        "value": m.Field.balanced((7, 13), "f4", receivers, 1),
    })
    return source, target


def quality(before, candidate, counts):
    local = unchanged = 0
    for rank, worker in enumerate(candidate):
        if worker in before:
            old = before.index(worker)
            local += counts[old][rank]
            unchanged += int(old == rank)
    return local, unchanged


class Geometry(unittest.TestCase):
    def test_union(self):
        bridge = e.Bridge([1, 2], (2, 0, 3))
        self.assertEqual(bridge.size, 4)
        self.assertEqual(bridge.before, (1, 2))
        self.assertEqual(bridge.member(0), e.Member(0, None, 1))
        self.assertEqual(bridge.member(1), e.Member(1, 0, None))
        self.assertTrue(bridge.member(1).leaving)
        self.assertTrue(bridge.member(3).joining)
        self.assertFalse(bridge.member(2).leaving)
        self.assertEqual(bridge.reverse().member(2), e.Member(2, 0, 1))
        self.assertEqual(bridge.reverse().reverse(), bridge)
        self.assertEqual(e.Bridge.prefix(1, 3), e.Bridge([0], range(3)))
        self.assertNotEqual(bridge.encode(), bridge.reverse().encode())
        for a, b in (([0, 0], [1]), ([], [0]), ([1], [2]), ([0], [128]), ({1}, [0]),
                     ([0], [False]), ([0], np.arange(129))):
            with self.assertRaises((ValueError, TypeError)):
                e.Bridge(a, b)
        with self.assertRaises(ValueError):
            bridge.member(4)
        with self.assertRaises(ValueError):
            bridge.check(2, 4)

    def test_pair_costs(self):
        first, last = placements()
        overlap = e.Ownership(first, last)
        self.assertEqual(overlap.counts, ((80, 64, 72), (60, 48, 48)))
        self.assertEqual(overlap.blocks, 7)
        transfer = overlap.bind()
        self.assertEqual(transfer.retained, 128)
        self.assertEqual(transfer.transferred, 244)
        self.assertEqual(transfer.counts, ((0, 64, 72), (60, 0, 48), (0, 0, 0)))
        self.assertEqual(transfer.work(0), e.Work(216, 140, 80, 136, 60, 196))
        self.assertEqual(transfer.work(0).outbound, 136)
        self.assertEqual(transfer.work(0).inbound, 60)
        self.assertEqual(transfer.work(0).arrays, 552)
        self.assertEqual(transfer.work(2), e.Work(0, 120, 0, 0, 120, 120))
        reverse = transfer.reverse()
        self.assertEqual(reverse.transferred, transfer.transferred)
        self.assertEqual(reverse.counts, tuple(zip(*transfer.counts)))
        self.assertEqual(reverse.reverse().signature(), transfer.signature())
        local = e.Ownership(first, first).bind()
        self.assertEqual(local.transferred, 0)
        self.assertFalse(local.windows)
        self.assertEqual(local.work(1).peak_staging, 0)

    def test_constraints(self):
        overlap = e.Ownership(*placements())
        plan = overlap.choose(allowed={0: [2], 2: [0]})
        self.assertEqual(plan.after, (2, 1, 0))
        for args in ({"before": [1]}, {"hosts": [1, 1, 1]}, {"allowed": {1: [3]}},
                     {"allowed": {0: []}}, {"allowed": {False: [1]}}, {"allowed": {3: [1]}}):
            with self.assertRaises((ValueError, TypeError)):
                overlap.choose(**args)
        with self.assertRaises(e.Infeasible) as caught:
            overlap.choose(allowed={2: [0, 1], 1: [1, 0], 0: [1]})
        self.assertEqual(caught.exception.workers, (0, 1))
        self.assertEqual(caught.exception.ranks, (0, 1, 2))

    def test_exact_assignment(self):
        rng = random.Random(55231)
        for trial in range(120):
            a, b = rng.randint(1, 6), rng.randint(1, 6)
            first, target = placements(a, b)
            before = list(range(a))
            offset = rng.randint(0, a)
            hosts = list(range(offset, offset + b))
            rng.shuffle(before)
            rng.shuffle(hosts)
            overlap = e.Ownership(first, target.permute(rng.sample(range(b), b)))
            allowed = {j: rng.sample(hosts, rng.randint(1, b)) for j in range(b)}
            possible = [quality(before, order, overlap.counts) for order in permutations(hosts)
                        if all(worker in allowed[j] for j, worker in enumerate(order))]
            if possible:
                result = overlap.choose(before=before, hosts=hosts, allowed=allowed)
                self.assertEqual(set(result.after), set(hosts))
                self.assertTrue(all(w in allowed[j] for j, w in enumerate(result.after)))
                actual = quality(before, result.after, overlap.counts)
                self.assertEqual(actual, max(possible), trial)
                self.assertEqual(overlap.bind(result).retained, actual[0])
            else:
                with self.assertRaises(e.Infeasible) as caught:
                    overlap.choose(before=before, hosts=hosts, allowed=allowed)
                witness = caught.exception
                self.assertLess(len(witness.workers), len(witness.ranks))
                for owner in witness.ranks:
                    self.assertTrue(set(allowed[owner]) <= set(witness.workers))

    def test_limits(self):
        source, target = placements()
        for key in ("window", "rounds", "cells", "pairs", "blocks"):
            with self.assertRaises(ValueError):
                e.Limits(**{key: 0})
            with self.assertRaises(TypeError):
                e.Limits(**{key: True})
        with self.assertRaisesRegex(ValueError, "intersection"):
            e.Ownership(source, target, limits=e.Limits(pairs=11))
        with self.assertRaisesRegex(ValueError, "block"):
            e.Ownership(source, target, limits=e.Limits(blocks=6))
        with self.assertRaisesRegex(ValueError, "rounds"):
            e.Ownership(source, target, limits=e.Limits(window=10, rounds=13)).bind()
        with self.assertRaisesRegex(ValueError, "matrix"):
            e.Ownership(source, target, limits=e.Limits(window=10, cells=125)).bind()
        with self.assertRaisesRegex(ValueError, "membership"):
            e.Ownership(source, target).bind(e.Bridge.prefix(3, 2))
        with self.assertRaisesRegex(ValueError, "names"):
            e.Ownership(source, m.Placement({"step": target["step"]}))
        with self.assertRaisesRegex(ValueError, "layout"):
            e.Ownership(source, m.Placement({"step": target["step"],
                                           "value": m.Field.balanced((7, 13), "u4", 3)}))

    def test_integral_windows(self):
        rng = random.Random(8151)
        for trial in range(160):
            size = rng.randint(1, 10)
            width = rng.randint(4, 160)
            matrix = tuple(tuple(0 if i == j else rng.randint(0, 49)
                                 for j in range(size)) for i in range(size))
            plan = windows.plan(matrix, e.Limits(window=width))
            bound = max(max(map(sum, matrix)), max(map(sum, zip(*matrix))))
            self.assertEqual(len(plan), (bound + width - 1) // width, trial)
            start = [[0] * size for _ in range(size)]
            for step in plan:
                self.assertTrue(0 < max(step.input_bytes) <= width)
                self.assertTrue(0 < max(step.output_bytes) <= width)
                for rank in range(size):
                    sent = 0
                    for seg in step.sends[rank]:
                        self.assertEqual(seg.start, start[rank][seg.receiver])
                        self.assertEqual(seg.size, step.counts[rank][seg.receiver])
                        self.assertEqual(seg.packed, sent)
                        self.assertIn(seg, step.receives[seg.receiver])
                        start[rank][seg.receiver] = seg.stop
                        sent += seg.size
                    self.assertEqual(sent, step.input_bytes[rank])
                    cursor = 0
                    for seg in step.receives[rank]:
                        self.assertEqual(seg.received, cursor)
                        cursor += seg.size
                    self.assertEqual(cursor, step.output_bytes[rank])
            self.assertEqual(tuple(map(tuple, start)), matrix)

    def test_sections(self):
        for shape in ((17,), (5, 7), (3, 4, 2, 5), (1, 2, 1, 1, 8, 1, 3, 2, 1)):
            array = np.arange(np.prod(shape)).reshape(shape)
            for first in range(array.size):
                for stop in range(first + 1, array.size + 1):
                    pieces = list(streams._sections(shape, first, stop))
                    self.assertLessEqual(len(pieces), 2 * len(shape) - 1)
                    actual = np.concatenate([array[s].ravel() for s in pieces])
                    self.assertTrue(np.array_equal(actual, array.ravel()[first:stop]))
