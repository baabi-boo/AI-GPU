# SPDX-License-Identifier: Apache-2.0
"""Physical attention replay, numeric attribution and static traffic checks."""

from dataclasses import replace
import json
import math
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, flash, reference, rv64, tile
from aigpu_cc.flash.online import State, read, reduce
from aigpu_cc.ir import ArithmeticFault
from aigpu_cc.tile.locality import CacheModel
from aigpu_cc.tile.trace import Direction, Range
from test_flash import arguments, chain, example, problem
from test_flash_simx import extreme, projected, suite


def plan_for(graph, *, keys=2, registers=1, slots=3, producers=1):
    return rv64.lower(graph, rv64.Options(block=24, max_blocks=2,
                      flash=flash.Policy(keys, registers, 2, slots=slots, producers=producers)))


class Traffic(unittest.TestCase):
    def test_full_and_partial_stream(self):
        p = problem(order="column", kind="bf16", mask="fp32", keys=9)
        selected = flash.lower(p, 40, flash.Policy(8, 1, 2, 2, 1, tile.Traversal("snake")))
        count = flash.counts(selected)
        global_only = flash.analyze(selected, local=False)
        self.assertFalse(global_only.local)
        self.assertEqual(global_only.read_bytes,
                         selected.cost.traffic.reads+7*selected.cost.traffic.mask_bytes)
        model = CacheModel(2, 2, 32, True)
        complete = flash.analyze(selected, model=model)
        self.assertTrue(complete.complete)
        self.assertTrue(complete.cache.evictions)
        self.assertTrue(all(group.worst == 1 for group in complete.local))
        self.assertEqual(complete.write_bytes, p.operation.type.nbytes)
        maximum = count.global_per_tile+count.local_per_tile
        scope = Range(0, 1, maximum)
        stream = list(flash.requests(selected, scope=scope))
        self.assertEqual(len(stream), maximum)
        self.assertEqual(sum(r.local for r in stream), count.local_per_tile)
        report = flash.analyze(selected, scope=scope)
        self.assertFalse(report.complete)
        self.assertEqual(report.count, 1)
        for request in stream:
            if request.direction is Direction.FILL:
                for lane, offset in enumerate(request.addresses):
                    item = flash.producer(selected, request.tile, request.step, offset)
                    self.assertEqual(item.worker, 8*request.warp+lane)
        with self.assertRaisesRegex(InvalidIR, "limit"):
            flash.requests(selected, scope=Range(0, 1, maximum-1))
        with self.assertRaises(InvalidIR):
            flash.analyze(selected, scope=Range(count.tiles))
        with self.assertRaises(InvalidIR):
            flash.analyze(selected, bases=replace(flash.Addresses.dense(selected), key=1))

    def test_addresses_and_route(self):
        p = problem(mask=None)
        program = flash.lower(p, 16, flash.Policy(2, 1, 2, 2))
        row = p.row(p.rows-1)
        route = flash.explain(program, row, 12, p.keys-1)
        self.assertEqual(route.output.row, row)
        self.assertTrue(route.output.live)
        self.assertIsNone(route.mask_offset)
        self.assertEqual(len(route.score), p.width)
        for term in route.score:
            self.assertEqual(term.query_offset, p.offset(flash.Operand.QUERY, row.point(term.feature)))
            self.assertEqual(term.key.index, (0, 1, p.keys-1, term.feature))
        self.assertLess(route.publication_epoch, route.consumption_epoch)
        self.assertEqual(route.describe()["value"]["index"], (0, 1, p.keys-1, 12))
        with self.assertRaises(InvalidIR):
            flash.producer(program, route.output.tile, 0, program.storage.stride)
        with self.assertRaises(InvalidIR):
            flash.Addresses.bind(program, {})
        b = Builder("self")
        x = b.input("x", (1, 2, 3, 3))
        g = b.finish(b.op("attention", x, x, x))
        stage = plan_for(g).stages[0]
        addresses = flash.Addresses.dense(stage.flash)
        self.assertEqual(addresses.query, addresses.value)
        with self.assertRaises(InvalidIR):
            replace(addresses, value=4).verify(stage.flash)
        self.assertTrue(flash.analyze(stage.flash, bases=addresses, local=False).complete)


class Execution(unittest.TestCase):
    def test_materialized_reference_and_masks(self):
        for graph, args in (suite(), chain(), example(window_right=1, mask=None), example(order="column")):
            expected = reference.evaluate(graph, args)
            runs = []
            for slots, producers in ((1, 1), (2, 1), (3, 1)):
                plan = plan_for(graph, slots=slots, producers=producers, registers=slots)
                observed = rv64.replay_flash(plan, args)
                runs.append(observed.outputs)
                exact = rv64.compare_flash(plan, observed, observed.outputs)
                self.assertTrue(all(x.exact for x in exact))
                self.assertEqual(len(observed.attention), len(expected))
                for name in expected:
                    np.testing.assert_allclose(expected[name].array(), observed.outputs[name].array(),
                                               rtol=1e-5, atol=5e-7, equal_nan=True)
            self.assertEqual(runs[0], runs[1])
            self.assertEqual(runs[1], runs[2])

    def test_partial_and_combined(self):
        graph, args = suite()
        plan = plan_for(graph)
        target = plan.stages[-1]
        single = rv64.replay_flash(plan, args, through=target)
        self.assertEqual(len(single.attention), 1)
        with self.assertRaises(InvalidIR):
            rv64.compare_flash(plan, single, single.outputs)
        complete = rv64.replay_flash(plan, args)
        with self.assertRaises(rv64.Mismatch):
            rv64.compare_flash(plan, complete, {**complete.outputs, "out2": Tensor.splat(graph.types["out2"], 42)})
        with self.assertRaises(InvalidIR):
            rv64.replay_flash(plan, args, watch=("missing", flash.Watch(flash.Row(0, 0, 0), 1)))
        with self.assertRaises(InvalidIR):
            rv64.replay_flash(plan, args, through=replace(target, ordinal=7))
        graph, args = projected()
        from aigpu_cc.wgmma import Policy
        policy = rv64.Options(wgmma=Policy(8), flash=flash.Policy())
        mixed = rv64.lower(graph, policy)
        replay = rv64.replay_flash(mixed, args)
        self.assertEqual(replay.describe()["reference"], "scheduled-attention-tfr-replay")
        self.assertTrue(replay.matrices)
        self.assertTrue(replay.attention)
        query = rv64.flash_operands(mixed, args, mixed.stages[1])
        self.assertEqual(query.matrices, replay.matrices)
        self.assertEqual(set(query.outputs), set(mixed.stages[1].operation.inputs))
        with self.assertRaises(InvalidIR):
            rv64.compare_tfr(mixed, replay, replay.outputs)
        with self.assertRaises(InvalidIR):
            rv64.flash_operands(mixed, args, mixed.stages[0])

    def test_replay_budgets(self):
        graph, args = suite()
        plan = plan_for(graph)
        outputs = sum(stage.operation.type.numel for stage in plan.stages)
        replay = rv64.replay_flash(plan, args, limits=reference.Limits(max_attention_scores=1),
                                   online_limits=flash.ReplayLimits(plan.work, outputs))
        self.assertTrue(replay.outputs)
        with self.assertRaises(InvalidIR):
            reference.evaluate(graph, args, limits=reference.Limits(max_attention_scores=1))
        for budget in (flash.ReplayLimits(plan.work-1, outputs), flash.ReplayLimits(plan.work, outputs-1)):
            with self.assertRaises(InvalidIR):
                rv64.replay_flash(plan, args, online_limits=budget)
        for bad in (None, 0, reference.Limits()):
            with self.assertRaises(InvalidIR):
                rv64.replay_flash(plan, args, online_limits=bad)
        with self.assertRaises(InvalidIR):
            rv64.replay_flash(plan, args, limits=reference.Limits(max_elements=2))

    def test_watch_online_updates(self):
        graph, inputs = extreme()
        plan = plan_for(graph, keys=1)
        row = flash.Row(0, 0, 0)
        watch = flash.Watch(row, 1, count=4)
        evaluation = rv64.replay_flash(plan, inputs, watch=("context", watch))
        sample = evaluation.attention[0].observation
        self.assertEqual(sample.value, 5.)
        self.assertEqual(sample.mass, 2.)
        self.assertEqual(sample.logsumexp, 800.+math.log(2.))
        self.assertEqual([item.update.weight for item in sample.samples], [1.]*4)
        self.assertEqual([item.update.rescale for item in sample.samples], [0., 0., 0., 1.])
        self.assertEqual(sample.samples[-1].numerator, 10.)
        self.assertTrue(np.all(np.isfinite(evaluation.outputs["context"].array())))
        self.assertEqual(evaluation.attention[0].receipt.underflows, 4)
        with self.assertRaises(InvalidIR):
            rv64.replay_flash(plan, inputs, watch=("context", replace(watch, start=1)))

    def test_nonfinite(self):
        graph, inputs = example(heads=1, kv=1, width=1, keys=3, queries=2, values=1, mask="fp32")
        plan = plan_for(graph)
        p = plan.stages[0].flash.problem
        blocked = Tensor.splat(graph.types["mask"], -math.inf)
        inputs["mask"] = blocked
        result = rv64.replay_flash(plan, inputs)
        self.assertEqual(result.attention[0].receipt.empties, 2)
        self.assertEqual(result.outputs["context"], Tensor.splat(graph.types["context"], 0.))
        empty = flash.sensitivity(p, inputs, p.row(1), 0)
        self.assertEqual(empty.active, 0)
        self.assertIsNone(empty.scheduled_winner)
        for bad in (math.nan, math.inf):
            inputs["mask"] = Tensor.splat(graph.types["mask"], bad)
            result = rv64.replay_flash(plan, inputs, watch=("context", flash.Watch(p.row(1), 0)))
            self.assertTrue(np.isnan(result.outputs["context"].array()).all())
            self.assertEqual(result.attention[0].receipt.invalid_rows, 2)
            json.dumps(result.describe(), allow_nan=False)
            with self.assertRaises(ArithmeticFault):
                flash.sensitivity(p, inputs, p.row(0), 0)
        inputs["mask"] = blocked
        inputs["value"] = Tensor.splat(graph.types["value"], math.nan)
        self.assertTrue(np.isnan(rv64.replay_flash(plan, inputs).outputs["context"].array()).all())
        with self.assertRaises(ArithmeticFault):
            flash.sensitivity(p, inputs, p.row(0), 0)


class Sensitivity(unittest.TestCase):
    def test_common_offset_does_not_hide_softmax_error(self):
        graph, args = example(heads=1, kv=1, width=8, keys=2, queries=1, values=1, mask=None, scale=1.)
        args["query"] = Tensor.splat(graph.types["query"], 1.)
        keys = [[2.**100, i, -2.**100, 0., 2.**64, 0., 0., 0.] for i in (0., 1.)]
        args["key"] = Tensor.from_array(np.asarray(keys, dtype="f4").reshape(1, 1, 2, 8))
        args["value"] = Tensor.from_array(np.array([0., 1.], dtype="f4").reshape(1, 1, 2, 1))
        p = flash.Problem.from_graph(graph, "context")
        report = flash.sensitivity(p, args, p.row(0), 0)
        self.assertEqual(report.max_score_change, 2.**64)
        self.assertEqual(report.score_spread, 1.)
        self.assertAlmostEqual(report.total_variation, 1./(1.+math.exp(-1.))-.5)
        self.assertLess(report.total_variation, report.variation_bound)
        self.assertLess(report.score_contribution, report.describe()["analytical_score_output_bound"])

    def test_cancellation(self):
        graph, inputs = example(heads=1, kv=1, width=8, keys=2, queries=1, values=1, mask=None, scale=1.)
        inputs["query"] = Tensor.splat(graph.types["query"], 1.)
        inputs["key"] = Tensor.from_array(np.array([1.e9, -1.e9, 0., 0., 1., 0., 0., 0.]+[0.]*8,
                                                    dtype="f4").reshape(1, 1, 2, 8))
        inputs["value"] = Tensor.from_array(np.array([0., 1.], dtype="f4").reshape(1, 1, 2, 1))
        program = plan_for(graph).stages[0].flash
        p = program.problem
        info = flash.sensitivity(p, inputs, p.row(0), 0)
        self.assertEqual(info.max_score_change, 1.)
        self.assertEqual(info.stored_output, .5)
        self.assertAlmostEqual(info.baseline_output, 1./(1.+math.exp(1.)))
        self.assertAlmostEqual(info.score_contribution, .5-info.baseline_output)
        self.assertGreater(info.total_variation, 0.)
        self.assertLess(info.total_variation, info.variation_bound)
        self.assertEqual(info.impacts[0].key, 0)
        self.assertGreater(info.impacts[0].cancellation, 1.e9)
        self.assertEqual(info.describe()["scheduled_output"], .5)
        with self.assertRaises(InvalidIR):
            flash.sensitivity(p, inputs, p.row(0), 0, limits=flash.SensitivityLimits(1))
        with self.assertRaises(InvalidIR):
            flash.sensitivity(p, inputs, p.row(0), 0, limits=flash.SensitivityLimits(2, 15))

    def test_small_tail(self):
        graph, inputs = example(heads=1, kv=1, width=8, keys=2, queries=1, values=1, mask=None, scale=1.)
        inputs["query"] = Tensor.splat(graph.types["query"], 1.)
        # Put the -40 term in the other butterfly subtree to preserve it.
        data = np.zeros((1, 1, 2, 8), dtype="f4")
        data[0, 0, 1] = [1.e10, -40., -1.e10, 0., -20., 0., 0., 0.]
        inputs["key"] = Tensor.from_array(data)
        inputs["value"] = Tensor.from_array(np.array([1., 0.], dtype="f4").reshape(1, 1, 2, 1))
        p = plan_for(graph).stages[0].flash.problem
        study = flash.sensitivity(p, inputs, p.row(0), 0)
        wanted = math.exp(-40)-math.exp(-60)
        self.assertAlmostEqual(study.total_variation/wanted, 1.)
        self.assertAlmostEqual(study.score_contribution/wanted, -1.)

    def test_single_element_and_errors(self):
        graph, args = example(order="column", kind="bf16", window_left=0)
        plan = plan_for(graph)
        p = plan.stages[0].flash.problem
        result = rv64.replay_flash(plan, args).outputs["context"]
        for row in (p.row(0), p.row(p.rows-1)):
            observed = flash.sensitivity(p, args, row, 12)
            self.assertEqual(observed.stored_output, result.array()[row.point(12)])
            self.assertLessEqual(observed.total_variation, observed.variation_bound+1e-15)
        with self.assertRaises(InvalidIR):
            read(args["key"], 1)
        with self.assertRaises(InvalidIR):
            reduce([1.], [1.])
        with self.assertRaises(InvalidIR):
            State(2).finish(p)
