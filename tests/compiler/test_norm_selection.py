# SPDX-License-Identifier: Apache-2.0
"""Numerical calibration, bounded candidate selection and standalone graph export."""

from dataclasses import replace
import json
import math
from unittest.mock import patch
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, dumps, loads, norm, rv64
from aigpu_cc.passes import CapacityError
from test_norm import arguments, compile_rows, example
from test_norm_precision import bind
import test_norm_cli


def source(output="float"):
    graph, args = example(shape=(3, 9), output=output)
    plan = compile_rows(graph)
    other = dict(args, x=Tensor.splat(graph.types["x"], 3.))
    return plan, (args, other)


class Screening(unittest.TestCase):
    def test_overflow_case(self):
        graph, _ = example(shape=(2, 8), output="float", residual=False, affine=0)
        p = compile_rows(graph).stages[0].norm.problem
        ordinary = Tensor.splat(p.source, 1.)
        extreme = Tensor.from_array(np.array([[1.]*8, [2.**127]*8], "f4"))
        observed = norm.screen(p, ((ordinary,), (extreme,)), block=16)
        self.assertEqual(len(observed.rankings), 6)
        self.assertEqual({r.mode.algorithm for r in observed.admitted}, {norm.Algorithm.WIDE})
        for entry in observed.rankings:
            measured = entry.observations
            if entry.admitted:
                self.assertEqual(measured.row_digest, observed.reference_rows)
                self.assertEqual(measured.skipped_rows, 0)
            else:
                self.assertIn("nonfinite", entry.violations)
                self.assertEqual(measured.skipped_rows, 1)
                self.assertEqual(measured.nonfinite, 8)
                self.assertEqual(measured.first_nonfinite, (1, 1))
                self.assertIsNone(measured.row_digest)
                self.assertEqual(measured.normalized.rows, 3)
        json.dumps(observed.describe(), allow_nan=False)

    def test_diagnostics(self):
        plan, feeds = source("dynamic")
        prog = plan.stages[0].norm
        cases = tuple(bind(prog, case) for case in feeds)
        bounds = norm.Thresholds(changed_codes=None, rms_normalized=1e-3, rms_reconstructed=0.)
        trial = norm.Mode("tree", 2)
        result = norm.screen(prog.problem, cases, block=32, thresholds=bounds, choices=(trial,))
        self.assertEqual(result.admitted, ())
        item, = result.rankings
        self.assertEqual(item.violations, ("rms_reconstructed",))
        measure = item.observations
        self.assertEqual(measure.compression.features, 54)
        self.assertEqual(measure.reconstructed.rows, 6)
        rows = []
        for case in cases:
            for i in range(prog.problem.rows):
                point = norm.isolate(prog.problem, case, i)
                check, = norm.study(point, choices=(("tree", 2),)).trials
                rows.append(check.encoded)
        peak = measure.reconstructed.peak
        winner = rows[peak.case*3+peak.row]
        self.assertEqual(peak.absolute, max(t.absolute for t in rows))
        self.assertEqual(peak.feature, winner.worst)
        self.assertEqual(measure.reconstructed.changed, sum(t.changed for t in rows))
        self.assertAlmostEqual(measure.reconstructed.rms,
                               math.sqrt(math.fsum(t.rms*t.rms for t in rows)/len(rows)))
        with self.assertRaisesRegex(InvalidIR, "no normalization"):
            result.install(plan.graph)

    def test_eligibility(self):
        plan, feeds = source("i8")
        prog = plan.stages[0].norm
        cases = tuple(bind(prog, case) for case in feeds)
        all_modes = norm.screen(prog.problem, cases, block=16)
        best = all_modes.best
        self.assertEqual(best.observations.changed_codes, 0)
        self.assertEqual(best.observations.changed_scales, 0)
        installed = all_modes.install(plan.graph)
        self.assertEqual(installed.outputs, plan.graph.outputs)
        selected = rv64.lower(installed, rv64.Options(block=16, max_blocks=32))
        self.assertEqual(selected.stages[0].norm, best.program)
        with self.assertRaises(InvalidIR):
            all_modes.install(plan.source)
        excluded = norm.screen(prog.problem, cases, block=16, max_work=best.program.cost.work-1)
        other = next(item for item in excluded.rankings if item.mode == best.mode)
        self.assertIn("work_budget", other.violations)

    def test_preflight(self):
        plan, feeds = source()
        prog = plan.stages[0].norm
        cases = tuple(bind(prog, case) for case in feeds)
        for kwargs in (dict(width=8), dict(rows=5), dict(operand_bytes=32), dict(lane_evaluations=377)):
            limits = norm.ScreeningLimits(**kwargs)
            with patch("aigpu_cc.norm.screening.isolate", side_effect=AssertionError("started too soon")):
                with self.assertRaises(CapacityError):
                    norm.screen(prog.problem, cases, block=16, limits=limits)
        once = norm.Mode("wide", 1)
        for modes in ((once, once), (norm.Mode("tree", 4),), (), [once]):
            with self.assertRaises(InvalidIR):
                norm.screen(prog.problem, cases, block=16, choices=modes)
        for cfg in (dict(changed_codes=True), dict(changed_scales=-1), dict(max_reconstructed=math.inf),
                    dict(max_normalized=math.nan), dict(rms_normalized=-.1)):
            with self.assertRaises(InvalidIR):
                norm.Thresholds(**cfg)
        b = Builder()
        x = b.input("x", (1, 3))
        y = b.op("normalize_apply", x, x, mode="rms_norm", residual=True)
        p = norm.Problem.from_graph(b.finish(y), y)
        with self.assertRaisesRegex(InvalidIR, "two different"):
            norm.screen(p, ((Tensor.splat(p.source, 0), Tensor.splat(p.source, 1)),), block=8)


class Selection(unittest.TestCase):
    def test_replay(self):
        plan, feeds = source()
        stage = plan.stages[0]
        policy = rv64.SelectionPolicy(tolerance=rv64.Tolerance(1e-5, 1e-6))
        answer = rv64.select_norm(plan, stage, feeds, policy=policy)
        self.assertEqual(answer.reason, "confirmed")
        self.assertIsNone(answer.selected.options.norm)
        self.assertTrue(all(not case.unacceptable for case in answer.attempts[-1].tests))
        self.assertEqual(len(answer.attempts[-1].tests), len(feeds))
        saved = loads(dumps(answer.graph))
        self.assertEqual(rv64.lower(saved, answer.selected.options).digest(), answer.selected.digest())
        digest = answer.digest()
        verified = rv64.verify_selection(plan, stage, feeds, policy=policy, expected_sha256=digest)
        self.assertEqual(verified, answer)
        with self.assertRaisesRegex(InvalidIR, "expected digest"):
            rv64.verify_selection(plan, stage, feeds[::-1], policy=policy, expected_sha256=digest)
        self.assertNotIn("device_sha256", json.dumps(answer.describe()))

    def test_rejected(self):
        plan, feeds = source()
        policy = rv64.SelectionPolicy(candidates=1)
        result = rv64.select_norm(plan, plan.stages[0], feeds, policy=policy)
        self.assertEqual(result.reason, "confirmation_budget")
        self.assertIsNone(result.selected)
        self.assertIn("mismatch", result.attempts[0].failure)
        self.assertTrue(result.attempts[0].tests[-1].unacceptable)
        with self.assertRaises(InvalidIR):
            _ = result.graph
        bad = replace(policy, thresholds=norm.Thresholds(max_normalized=0.))
        local = rv64.select_norm(plan, plan.stages[0], feeds, policy=bad)
        self.assertEqual(local.reason, "no_admissible_modes")
        self.assertEqual(local.attempts, ())

    def test_plan_boundaries(self):
        plan, feeds = source()
        second = compile_rows(plan.source, block=8, cache="input")
        with self.assertRaisesRegex(InvalidIR, "automatic"):
            rv64.select_norm(second, second.stages[0], feeds)
        with self.assertRaisesRegex(InvalidIR, "stage"):
            rv64.select_norm(second, plan.stages[0], feeds)
        for policy in (rv64.SelectionPolicy(input_bytes=64), rv64.SelectionPolicy(confirmations=1)):
            with patch("aigpu_cc.rv64.norm_select.replay_scheduled", side_effect=AssertionError("replayed")):
                with self.assertRaises(CapacityError):
                    rv64.select_norm(plan, plan.stages[0], feeds, policy=policy)

    def test_unused_costs(self):
        b = Builder()
        x = b.input("x", (1, 7))
        b.op("broadcast", x, shape=(4096, 7))
        g = b.finish(b.op("layer_norm", x))
        plan = compile_rows(g)
        simple = rv64.SelectionPolicy(tolerance=rv64.Tolerance(1e-5, 1e-6))
        policy = replace(simple, reference=replace(simple.reference, max_elements=128))
        result = rv64.select_norm(plan, plan.stages[0], (arguments(g),), policy=policy)
        self.assertIsNotNone(result.selected)

    def test_pipeline(self):
        b = Builder("composition")
        x = b.input("x", (3, 7))
        first = b.op("layer_norm", x, axis=-1, name="first")
        activated = b.op("relu", first)
        final = b.op("rms_norm", activated, axis=-1, name="last")
        g = b.finish(first, final)
        plan = compile_rows(g, algorithm="ordered", warps=2)
        stage = next(s for s in plan.stages if s.operation.name == "last")
        policy = rv64.SelectionPolicy(tolerance=rv64.Tolerance(1e-5, 2e-6))
        answer = rv64.select_norm(plan, stage, (arguments(g),), policy=policy)
        self.assertEqual(answer.graph.values["first"], plan.graph.values["first"])
        self.assertNotEqual(answer.graph.values["last"], plan.graph.values["last"])
        self.assertEqual(answer.attempts[-1].tests[0].outputs, 2)


class Commands(unittest.TestCase):
    invoke = test_norm_cli.Commands.invoke
    setUp = test_norm_cli.Commands.setUp

    def test_select(self):
        command = ("norm", "select", self.graph, "--inputs", self.inputs, "--extra-inputs", self.inputs)
        record = json.loads(self.invoke(*command))
        self.assertEqual(record["reason"], "confirmed")
        self.assertEqual(record["screen"]["rows"], 6)
        digest = record["selection_sha256"]
        selected = self.invoke(*command, "--sha256", digest, "--graph-only")
        self.graph.write_text(selected)
        text = self.invoke("norm", "ir", self.graph, "--authored")
        self.assertIn("algorithm "+record["attempts"][-1]["mode"]["algorithm"], text)
        self.assertEqual(self.invoke("norm", "select", self.graph, "--inputs", self.inputs,
                                     "--authored", "--graph-only"), selected)

    def test_limits(self):
        command = ("norm", "select", self.graph, "--inputs", self.inputs)
        for key, value in (("--code-changes", -1), ("--scale-changes", -1), ("--sha256", "0"*64),
                           ("--width-limit", 0), ("--operand-limit", 1), ("--max-normalized", "nan"),
                           ("--candidate-limit", 13), ("--lane-limit", 1), ("--row-limit", 2)):
            self.invoke(*command, key, value, expected=1)
        report = json.loads(self.invoke(*command, "--rms-reconstructed", 0))
        self.assertIsNone(report["selected_graph_sha256"])
        self.invoke(*command, "--rms-reconstructed", 0, "--graph-only", expected=1)


if __name__ == "__main__":
    unittest.main()
