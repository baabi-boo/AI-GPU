# SPDX-License-Identifier: Apache-2.0
"""Register allocation differential tests independent of floating arithmetic and the assembler."""

from dataclasses import replace
import random
import unittest

from aigpu_cc import InvalidIR, regalloc as r
from aigpu_cc.passes import CapacityError


def combine(dest, inputs):
    # Asymmetry makes operand reversals observable. Use bounded
    # integers even with deep reconvergence.
    total = dest+3
    for x in inputs:
        total = (total*65537+x) & 0xffffffff
    return total


def evaluate(block, allocation):
    values = [0x80000001*i for i in range(block.arity)]
    for dest in block.operations:
        values.append(combine(dest, [values[x] for x in block.args(dest)]))
    bank = [None]*allocation.registers
    scratch = [None]*allocation.cost.slots
    for action in allocation.actions:
        slot, dest = action.slot, action.register
        if action.kind == "eval":
            bank[dest] = combine(action.value, [bank[x] for x in action.sources])
        elif action.kind == "spill":
            scratch[slot] = bank[dest]
        elif action.kind == "load":
            bank[dest] = values[action.value]
        elif action.kind == "reload":
            bank[dest] = scratch[slot]
        elif action.kind == "write":
            return values[-1], bank[dest]
    raise AssertionError("missing output")


def dag(random):
    count = random.randrange(1, 9)
    available = list(range(count))
    terms = []
    for _ in range(random.randrange(1, 16)):
        x = random.choice(available)
        y = random.choice(available)
        if random.randrange(2):
            available.remove(x)
        terms.append((x, y) if random.randrange(4) else (x,))
        available.append(count+len(terms)-1)
    while len(available) > 1:
        x = available.pop(random.randrange(len(available)))
        y = available.pop(random.randrange(len(available)))
        terms.append((x, y))
        available.append(count+len(terms)-1)
    return r.Block(count, terms)


class Flow(unittest.TestCase):
    def setUp(self):
        # Values 4 and 5 survive a pair of unrelated input loads.
        self.block = r.Block(4, [(0,), (1,), (2, 3), (4, 6), (5, 7)])
        self.live = r.Liveness.analyze(self.block)

    def test_read_before_write(self):
        live = r.Liveness.analyze(r.Block(2, [(0, 1), (2, 2), (3,)]))
        self.assertEqual(live.peak, 2)
        self.assertEqual(live.edges, ((0, 1),))
        self.assertEqual(live.intervals[2], r.Interval(2, 1, 2, (1,)))
        self.assertEqual(live.pressure, (2, 1, 1, 1, 1, 1, 1))
        self.assertEqual(live.block.users[2], (3,))
        self.assertEqual(live.block.distances, (3, 3, 2, 1, 0))
        self.assertEqual(live.block.weights, (1, 1, 2, 2, 2))
        self.assertFalse(live.intervals[2].overlaps(live.intervals[3]))
        self.assertEqual(r.linear(live, 2).cost.traffic, 3)
        self.assertFalse(r.assign(live, 2).spilled)

    def test_malformed(self):
        for inputs, args in ((0, []), (2, []), (2, [(0,)]), (1, [(1,)]),
                             (1, [()]), (1, [(0, True)]), (1, [(0, 0, 0)])):
            with self.assertRaises(InvalidIR):
                r.Block(inputs, args)
        for seq in ((4, 5), (4, 5, 6, 8, 7), (4, 5, 6, 7, 7)):
            with self.assertRaises(InvalidIR):
                r.Liveness(self.block, seq)
        for args in ({"algorithm": []}, {"order": 1}, {"max_slots": -1}):
            with self.assertRaises(InvalidIR):
                r.Search(self.block, 3, **args)
        for k in (1, 33, True, 5.):
            with self.assertRaises(InvalidIR):
                r.Search(self.block, k)
        with self.assertRaises(InvalidIR):
            r.Action("load", 3, 1, slot=1)
        with self.assertRaises(InvalidIR):
            r.Action("eval", 3, 1)
        with self.assertRaises(InvalidIR):
            r.Action("reload", 3, 1)

    def test_identity(self):
        item = r.Search(r.Block(1, ()), 2)
        self.assertEqual(len(item.candidates), 2)
        for choice in item.candidates:
            self.assertEqual(choice.allocation.actions, (r.Action("load", 0, 0), r.Action("write", 0, 0)))
            self.assertEqual(choice.allocation.live.peak, 1)

    def test_colors(self):
        live = self.live
        self.assertEqual(live.peak, 4)
        assigned = r.assign(live, 3)
        self.assertEqual(assigned.scratch, (1, 2))
        self.assertTrue(assigned.spilled)
        self.assertTrue(assigned.candidates)
        bad = replace(assigned, colors=(0,)*self.block.count)
        with self.assertRaisesRegex(InvalidIR, "interfering"):
            bad.verify(live, 3)
        with self.assertRaisesRegex(InvalidIR, "physical color"):
            replace(assigned, colors=(2,)*self.block.count).verify(live, 3)
        with self.assertRaises(CapacityError):
            r.Search(self.block, 2, max_slots=0, order="source")
        reordered = r.Search(self.block, 2, max_slots=0)
        self.assertNotEqual(reordered.best.live.sequence, live.sequence)
        self.assertEqual(reordered.best.cost.slots, 0)

    def test_actions(self):
        allocation = r.linear(self.live, 2)
        steps = list(allocation.actions)
        self.assertEqual(len(steps), allocation.cost.instructions)
        registers = list(allocation.trace())
        self.assertEqual(registers[-1].registers[steps[-1].register], self.block.result)
        for index, entry in enumerate(steps):
            if entry.kind in ("spill", "write", "reload"):
                changed = steps.copy()
                changed[index] = replace(entry, value=(entry.value+1) % self.block.count)
                with self.assertRaises(InvalidIR):
                    replace(allocation, actions=changed)
        swap = next(i for i, entry in enumerate(steps) if len(entry.sources) == 2)
        steps[swap] = replace(steps[swap], sources=steps[swap].sources[::-1])
        with self.assertRaisesRegex(InvalidIR, "operand identities"):
            replace(allocation, actions=steps)
        with self.assertRaisesRegex(InvalidIR, "output write|finish"):
            replace(allocation, actions=allocation.actions[:-1])

    def test_dependencies(self):
        allocation = r.color(self.live, 2)
        deps = r.Dependencies(allocation)
        self.assertEqual({edge.hazard for edge in deps.edges}, {"RAW", "WAR", "WAW"})
        self.assertEqual({edge.space for edge in deps.edges}, {"register", "slot"})
        self.assertTrue(all(e.source < e.target for e in deps.edges))
        self.assertEqual(deps.describe()["flow_depth"], deps.flow)
        for i, (flow, physical) in enumerate(zip(deps.flow, deps.physical)):
            self.assertGreaterEqual(physical, flow)
            self.assertEqual(len(deps.chain(i)), physical)
            self.assertEqual(len(deps.chain(i, flow_only=True)), flow)
            if flow:
                self.assertIn(deps.chain(i)[-1], deps.arrivals(i))
        self.assertGreater(deps.physical[-1], deps.flow[-1])

    def test_varied_reconvergence(self):
        rng = random.Random(23)
        for _ in range(50):
            block = dag(rng)
            for count in (2, 3, 7, 20):
                search = r.Search(block, count)
                self.assertEqual(search.describe()["selected"], search.selected)
                scores = [candidate.score for candidate in search.candidates]
                self.assertEqual(scores[search.selected], min(scores))
                for candidate in search.candidates:
                    placement = candidate.allocation
                    self.assertEqual(placement.live.sequence, r.order(block, candidate.order))
                    expected, actual = evaluate(block, placement)
                    self.assertEqual(expected, actual)
                    if count >= placement.live.peak:
                        self.assertEqual(placement.cost.slots, 0)
                        self.assertEqual(placement.cost.repeated_loads, 0)


if __name__ == "__main__":
    unittest.main()
