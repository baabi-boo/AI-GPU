# SPDX-License-Identifier: Apache-2.0
"""Guarded expert compaction, corpus identity and device-address accounting."""

from dataclasses import replace
import itertools
import json
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import InvalidIR, Tensor, moe, reference, rv64
from aigpu_cc.ir import ArithmeticFault
from aigpu_cc.passes import CapacityError
from aigpu_cc.tile.trace import Direction, Operand, Range
from test_moe import bind, compile_layer, example


def bank_example(router="selected", *, direct=False, alias=False, layout="column"):
    g, data = example(router=router, tokens=2, experts=8, outputs=9, hidden=7, width=5,
                      k=2, layout=layout, direct=direct, cache_operands=alias, kind="bf16")
    graph = g.specialize({k: data.pop(k) for k in ("up", "gate", "down") if k in data})
    cases = []
    for ids in ([[4, 7], [4, 2]], [[2, 4], [7, 2]]):
        sample = dict(data)
        if router == "external":
            sample["ids"] = Tensor.from_array(ids, g.types["ids"])
        else:
            logits = np.full((2, 8), -1.)
            for i, (a, b) in enumerate(ids):
                logits[i, a] = 1.
                logits[i, b] = 2.
            sample["logits"] = Tensor.from_array(logits, g.types["logits"])
        cases.append(sample)
    return graph, tuple(cases)


def miss(graph, data):
    if "ids" in data:
        return {**data, "ids": Tensor.splat(graph.types["ids"], 5)}
    return {**data, "logits": Tensor.splat(graph.types["logits"], 0.)}


class Bank(unittest.TestCase):
    def test_calibrated(self):
        for router, direct, alias in itertools.product(moe.Router, (True, False), (True, False)):
            with self.subTest(router=router, direct=direct, alias=alias):
                graph, cases = bank_example(router.value, direct=direct, alias=alias)
                plan = compile_layer(graph)
                stage = plan.stages[0]
                p = stage.moe.problem
                bank = moe.Bank.inspect(plan.graph, p.operation.name)
                self.assertEqual(bank.bytes_per_expert, 2*7*(5*(1 if alias else 2)+9))
                limit = rv64.ExpertPolicy(bank.compact_bytes(3))
                selected = rv64.select_experts(plan, stage, cases, policy=limit)
                reduction = selected.reduction
                self.assertEqual(selected.visits, (3, 3, 2))
                self.assertEqual(reduction.residents, (2, 4, 7))
                self.assertEqual(reduction.bank, bank)
                self.assertEqual(reduction.saved_bytes, bank.original_bytes-limit.constant_bytes)
                self.assertEqual(selected.graph.inputs, plan.graph.inputs)
                self.assertEqual(selected.graph.outputs, plan.graph.outputs)
                mapping = selected.graph.values[reduction.mapping]
                self.assertEqual(mapping.value.array().tolist(), [-1, -1, 0, -1, 1, -1, -1, 2])
                for name in reduction.bank.names:
                    original = plan.graph.values[name].value
                    new = selected.graph.values[name].value
                    self.assertEqual(original.type.layout, new.type.layout)
                    np.testing.assert_array_equal(new.array(), original.array()[[2, 4, 7]])
                self.assertEqual(len(selected.confirmations), 2)
                self.assertTrue(selected.selected.stages[0].moe.problem.mapped)
                self.assertEqual(selected.selected.stages[0].moe.problem.experts, 8)
                self.assertEqual(selected.selected.stages[0].moe.problem.resident, 3)
                json.dumps(selected.describe(), allow_nan=False)
                feed = miss(graph, cases[0])
                rv64.replay_scheduled(plan, feed)
                with self.assertRaisesRegex(ArithmeticFault, "not resident"):
                    rv64.replay_scheduled(selected.selected, feed)
                with self.assertRaisesRegex(ArithmeticFault, "not resident"):
                    reference.evaluate(selected.graph, feed)

    def test_confirmation(self):
        graph, cases = bank_example()
        plan = compile_layer(graph)
        stage = plan.stages[0]
        limit = rv64.ExpertPolicy(1024)
        selected = rv64.select_experts(plan, stage, cases, policy=limit)
        digest = selected.digest()
        verified = rv64.verify_experts(plan, stage, cases, policy=limit, expected_sha256=digest)
        self.assertEqual(verified.digest(), digest)
        with self.assertRaisesRegex(InvalidIR, "expected digest"):
            rv64.verify_experts(plan, stage, cases[::-1], policy=limit, expected_sha256=digest)
        with self.assertRaisesRegex(InvalidIR, "SHA-256"):
            rv64.verify_experts(plan, stage, cases, policy=limit, expected_sha256="bad")
        for opts in (dict(cases=1), dict(input_bytes=1), dict(max_routes=7), dict(constant_bytes=1)):
            with self.assertRaises(InvalidIR):
                rv64.select_experts(plan, stage, cases, policy=replace(limit, **opts))
        with self.assertRaisesRegex(InvalidIR, "already mapped"):
            moe.Bank.inspect(selected.graph, "out")
        with self.assertRaisesRegex(InvalidIR, "shared or returned"):
            moe.Bank.inspect(replace(plan.graph, outputs=("out", "gate")), "out")
        with self.assertRaisesRegex(InvalidIR, "constant"):
            moe.Bank.inspect(example(direct=True)[0], "out")
        for invalid in ((-1,), (1, True), (1, 1), (8,), (), tuple(range(8))):
            with self.assertRaises(InvalidIR):
                moe.compact(plan.graph, "out", invalid, budget=65536)

    def test_budget_before_payload_copy(self):
        graph, cases = bank_example("external", layout="row")
        plan = compile_layer(graph)
        stage = plan.stages[0]
        bank = moe.Bank.inspect(plan.graph, "out")
        policy = rv64.ExpertPolicy(bank.compact_bytes(3)-1)
        self.assertEqual(bank.capacity(policy.constant_bytes), 2)
        zero = tuple({**s, "weights": Tensor.splat(s["weights"].type, 0)} for s in cases)
        with patch("aigpu_cc.moe.compact._slice", side_effect=AssertionError("early copy")):
            with self.assertRaisesRegex(CapacityError, "expert constants need"):
                rv64.select_experts(plan, stage, zero, policy=policy)

    def test_route_diagnostic(self):
        graph, cases = bank_example("full")
        plan = compile_layer(graph)
        selection = rv64.select_experts(plan, plan.stages[0], cases, policy=rv64.ExpertPolicy(1024))
        stage = selection.selected.stages[0]
        program, p = stage.moe, stage.moe.problem
        args = bind(program, selection.graph.bindings(cases[0]))
        choices = moe.Routes(p, args).at(0).choices
        self.assertEqual([(c.expert, c.table) for c in choices], [(7, 2), (4, 1)])
        observed = moe.explain(p, args, 0, 2)
        self.assertEqual(observed["branches"][0]["table"], 2)
        self.assertEqual(observed["output"], float(moe.execute(p, args).array()[0, 2]))
        table_reads = [r for r in moe.requests(program, args) if r.operand == Operand.EXPERT_MAP]
        self.assertEqual(len(table_reads), stage.moe.grid.tiles*p.k)
        self.assertTrue(moe.analyze(program, args).complete)


class Footprint(unittest.TestCase):
    def test_warp_addresses(self):
        for router, cache, layout in itertools.product(moe.Router, (True, False), ("row", "column")):
            with self.subTest(router=router, cache=cache, layout=layout):
                graph, feed = example(router=router.value, tokens=2, layout=layout, hidden=10,
                                      width=3, outputs=33, residual=True)
                program = compile_layer(graph, cache_tokens=cache, hidden_tile=9).stages[0].moe
                data = bind(program, feed)
                report = moe.analyze(program, data)
                self.assertTrue(report.complete)
                self.assertGreater(report.read_misses, 0)
                self.assertEqual(report.write_bytes, 33*2*4)
                self.assertEqual(report.read_bytes+report.write_bytes, program.cost.traffic.global_bytes)
                addresses = moe.Addresses.dense(program)
                requests = list(moe.requests(program, data, bases=addresses))
                self.assertEqual(moe.counts(program).total, len(requests))
                stores = [r for r in requests if r.direction == Direction.WRITE]
                self.assertEqual(sum(r.active for r in stores), 66)
                writes = sorted(x-addresses.result for r in stores for x in r.addresses if x is not None)
                self.assertEqual(writes, list(range(0, 66*4, 4)))
                columns = next(r for r in requests if r.operand == Operand.DOWN)
                step = columns.addresses[1]-columns.addresses[0]
                self.assertEqual(step, 4 if layout == "row" else 40)
                self.assertTrue(all(r.active for r in requests))
                for first, count in ((0, 1), (1, 1), (1, 2), (2, 2)):
                    window = Range(first, count)
                    required = moe.counts(program, scope=window).total
                    self.assertEqual(required, sum(first <= r.tile < first+count for r in requests))
                    self.assertEqual(len(list(moe.requests(program, data, scope=window))), required)
                json.dumps(report.describe(), allow_nan=False)

    def test_budgets(self):
        graph, feed = example(tokens=1, router="selected", cache_operands=True,
                              hidden=3, width=2, outputs=3, residual=False)
        program = compile_layer(graph, cache_tokens=True).stages[0].moe
        args = bind(program, feed)
        bases = moe.Addresses.dense(program)
        self.assertEqual(bases.inputs[1], bases.inputs[3])
        malformed = replace(bases, inputs=(*bases.inputs[:3], 12, *bases.inputs[4:]))
        with self.assertRaises(InvalidIR):
            moe.analyze(program, args, bases=malformed)
        required = moe.counts(program).total
        with patch.object(moe.Routes, "at", side_effect=AssertionError("early data read")):
            with self.assertRaisesRegex(CapacityError, "requires"):
                next(moe.requests(program, args, scope=Range(limit=required-1)))
        partial = list(moe.requests(program, args, scope=Range(limit=required)))
        self.assertEqual(len(partial), required)
        with self.assertRaises(InvalidIR):
            moe.counts(program, scope=Range(first=program.grid.tiles))


if __name__ == "__main__":
    unittest.main()
