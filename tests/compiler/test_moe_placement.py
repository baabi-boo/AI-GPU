# SPDX-License-Identifier: Apache-2.0
"""Cross-check cache-driven placement with freshly emitted, fully mapped expert traces."""

from dataclasses import replace
import itertools
import json
import unittest
from unittest.mock import patch

from aigpu_cc import InvalidIR, Tensor, moe, rv64
from aigpu_cc.passes import CapacityError
from aigpu_cc.tile.locality import CacheModel
from test_moe import bind, compile_layer
from test_moe_bank import bank_example


def placement(*, router="full", layout="column", candidates=8, sets=4):
    graph, cases = bank_example(router, layout=layout)
    plan = compile_layer(graph, block=8, columns=1, hidden_tile=4)
    policy = moe.PlacementPolicy(model=CacheModel(sets=sets, ways=1, line_bytes=32),
                                 candidates=candidates)
    return plan, cases, rv64.ExpertPolicy(1024, placement=policy)


class Search(unittest.TestCase):
    def test_exhaustive(self):
        plan, cases, policy = placement()
        stage = plan.stages[0]
        choice = rv64.select_experts(plan, stage, cases, policy=policy)
        selected = choice.placement
        self.assertTrue(selected.exhaustive)
        self.assertEqual(len(selected.trials), 6)
        self.assertEqual(selected.original.slots, (0, 1, 2))
        self.assertEqual({t.slots for t in selected.trials}, set(itertools.permutations(range(3))))
        self.assertEqual(choice.reduction.residents, selected.reorder((2, 4, 7)))
        self.assertEqual(choice.visits, tuple({2: 3, 4: 3, 7: 2}[i] for i in choice.reduction.residents))
        self.assertGreater(selected.visits, selected.requests)
        self.assertGreaterEqual(selected.original.misses, selected.best.misses)
        for trial in selected.trials:
            order = tuple((2, 4, 7)[i] for i in trial.slots)
            graph = moe.compact(plan.graph, "out", order, budget=1024).graph
            candidate = rv64.lower(graph, plan.options)
            program = candidate.stages[0].moe
            observed = []
            for feed in cases:
                args = bind(program, graph.bindings(feed))
                report = moe.analyze(program, args, bases=selected.bases, model=policy.placement.model)
                observed.append(moe.Locality.from_report(report))
            self.assertEqual(trial.cases, tuple(observed))
        json.dumps(choice.describe(), allow_nan=False)

    def test_exchange_search(self):
        plan, cases, policy = placement(router="external", layout="row", candidates=4)
        stage = plan.stages[0]
        choice = rv64.select_experts(plan, stage, cases, policy=policy)
        report = choice.placement
        self.assertFalse(report.exhaustive)
        self.assertEqual(len(report.trials), 4)
        self.assertEqual(len({t.slots for t in report.trials}), 4)
        self.assertLessEqual(report.best.priority, report.original.priority)
        checked = rv64.verify_experts(plan, stage, cases, policy=policy, expected_sha256=choice.digest())
        self.assertEqual(choice.digest(), checked.digest())
        model = CacheModel(sets=1, ways=1, line_bytes=64, write_allocate=True)
        other = replace(policy, placement=replace(policy.placement, model=model))
        revised = rv64.select_experts(plan, stage, cases, policy=other)
        self.assertNotEqual(revised.digest(), checked.digest())
        self.assertEqual(revised.confirmations, checked.confirmations)

    def test_bounds(self):
        plan, cases, policy = placement()
        stage = plan.stages[0]
        choice = rv64.select_experts(plan, stage, cases, policy=replace(policy, placement=None))
        program = choice.selected.stages[0].moe
        p = program.problem
        samples = tuple(bind(program, choice.graph.bindings(a)) for a in cases)
        with self.assertRaisesRegex(InvalidIR, "mapped"):
            moe.place(stage.moe, samples)
        small = replace(policy.placement, requests=moe.counts(program).total)
        with patch("aigpu_cc.moe.placement._record", side_effect=AssertionError("early capture")):
            with self.assertRaisesRegex(CapacityError, "needs"):
                moe.place(program, samples, policy=small)
            with self.assertRaisesRegex(CapacityError, "slot"):
                moe.place(program, samples, policy=replace(small, residents=1))
        with patch("aigpu_cc.moe.placement._measure", side_effect=AssertionError("early search")):
            with self.assertRaisesRegex(CapacityError, "address"):
                moe.place(program, samples, policy=replace(policy.placement, visits=1))
        changed = list(samples[1])
        changed[p.mapping] = Tensor.splat(p.inputs[p.mapping], 0)
        with self.assertRaisesRegex(InvalidIR, "fixed"):
            moe.place(program, (samples[0], tuple(changed)))
        for kwargs in ({"requests": 0}, {"model": 1}, {"candidates": False}, {"residents": 1 << 30}):
            with self.assertRaises(InvalidIR):
                moe.PlacementPolicy(**kwargs)


if __name__ == "__main__":
    unittest.main()
