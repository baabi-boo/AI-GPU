# SPDX-License-Identifier: Apache-2.0
"""Calibration envelopes and CLI exchange without a device requirement."""

import contextlib
from dataclasses import replace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import InvalidIR, Tensor, rv64
from aigpu_cc.frontend import write_checkpoint
from aigpu_cc.ir.codec import encode_json, decode_json
from aigpu_cc.passes import CapacityError
from aigpu_triton import ragged as r, tuning as t
from aigpu_triton.ragged import cli
from test_ragged_simx import fixture, OPERATIONS, SHAPE
from test_tuning_simx import command


def dispatch(*args, expected=0):
    out, error = StringIO(), StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(error):
        code = cli.main(list(map(str, args)))
    if expected != code:
        raise AssertionError(f"{args}: exit {code}, {out.getvalue()[:200]}, {error.getvalue()}")
    return error.getvalue() if code == 1 else decode_json(out.getvalue())


class Costs(unittest.TestCase):
    def test_knobs(self):
        choices = t.expand(base=t.Config(backend="rows"), fold_warps=(1, 2), fold_chunk=(1, 4),
                           fold_wide=(True, False), scan_chunk=(1, 2), scan_wide=(True, False))
        self.assertEqual(len(choices), 32)
        self.assertEqual(len({item.digest() for item in choices}), 32)
        for item in choices:
            self.assertEqual(t.Config.parse(item.describe()), item)
            self.assertEqual(item.reductions.chunk, item.fold_chunk)
            self.assertEqual(item.scans.wide, item.scan_wide)
        for kwargs in (dict(scan_chunk=2), dict(fold_wide=True), dict(backend="rows", fold_warps=4),
                       dict(backend="scan", fold_warps=1), dict(backend="fold", scan_wide=True),
                       dict(backend="fold", fold_local_bytes=-1), dict(backend="scan", scan_min_width=0),
                       dict(backend="scan", scan_wide=1), dict(backend="rows", staging="both"),
                       dict(backend="rows", num_stages=2), dict(backend="rows", num_warps=3, fold_warps=2)):
            with self.assertRaises(InvalidIR):
                t.Config(**kwargs)

    def test_accounting(self):
        p = fixture(*OPERATIONS[-1]).program
        config = p.config(fold_warps=2, scan_chunk=2, fold_chunk=2)
        plan = r.lower(p, 0, config=config)
        rows = t.Rows.inspect(plan)
        factors = rows.describe()
        self.assertEqual({x.execution for x in rows.stages}, {"fold", "scan"})
        self.assertGreater(factors["shift_words"], 0)
        self.assertGreater(factors["blocked_warps"], 0)
        self.assertGreater(factors["local_exchange"], 0)
        self.assertEqual(factors["utilization"], factors["live_scalar_slots"]/factors["issued_scalar_slots"])
        for x in rows.stages:
            self.assertLessEqual(0., x.imbalance)
            self.assertGreater(x.arithmetic, 0)
            self.assertGreater(x.memory, 0)
            self.assertGreater(x.operand_bytes, 0)
            self.assertGreater(x.output_bytes, 0)
        fallback = r.lower(p, 0, config=t.Config())
        self.assertIsNone(t.Rows.inspect(fallback).describe()["utilization"])
        with self.assertRaises(InvalidIR):
            t.RowCost.inspect(fallback.stages[0])
        with self.assertRaises(InvalidIR):
            r.lower(p, 0, config=p.config(scan_min_width=9))

    def test_calibration_and_multiple_shapes(self):
        shape = r.Shape([1, 2, 8, 5, 0, 1, 3, 3, 6, 7, 10, 13])
        call = fixture(*OPERATIONS[-1], shape, limits=r.Limits(programs=2), penalty=0)
        p = call.program
        configs = (p.config(), p.config(scan_chunk=2, fold_chunk=2, fold_warps=2))
        search = r.Search(t.Space(configs, policy=t.Policy(t.Budget(repetitions=1))), representatives=2)
        plan = search.plan(p)
        self.assertEqual(plan.reservation.builds, 4)
        self.assertEqual(plan.reservation.invocations, 6)
        self.assertEqual(len(plan.groups), 2)
        self.assertEqual(plan.describe()["application_runs"], 6)
        first, last = plan.groups
        self.assertEqual(first.geometry, (2, 8))
        self.assertEqual(first.ordinals, tuple(range(5)))
        self.assertEqual(last.geometry, (2, 16))
        self.assertEqual(last.ordinals, (5,))
        self.assertEqual([x.weight for x in first.samples], [2, 3])
        self.assertEqual([x.ordinal for x in first.samples], [0, 3])
        for group in plan.groups:
            corpus = plan.corpus(call, group)
            self.assertEqual(corpus.nbytes, group.selection.reservation.corpus_bytes)
            self.assertEqual(len(corpus.cases), len(group.samples))
            with self.assertRaises(InvalidIR):
                plan.corpus(call, replace(group))
            for sample, case in zip(group.samples, corpus.cases, strict=True):
                self.assertEqual(sample.weight, case.weight)
                self.assertLessEqual(sample.minimum, sample.live)
                self.assertLessEqual(sample.live, sample.maximum)
            self.assertEqual(t.prepare(corpus).selection.digest(), group.selection.digest())
        self.assertEqual(len(plan.digest()), 64)
        for field, value in plan.describe()["calibration_reservation"].items():
            if value > 1:
                quota = replace(search.quota, **{field: value-1})
                with self.assertRaisesRegex(CapacityError, field):
                    replace(search, quota=quota).plan(p)

    def test_search_controls(self):
        call = fixture(*OPERATIONS[-1])
        with self.assertRaisesRegex(InvalidIR, "constexpr"):
            r.Search(t.Space([t.Config({"WIDTH": 8})]))
        for n in (0, 17, True):
            with self.assertRaises(InvalidIR):
                r.Search(t.Space([t.Config()]), representatives=n)
        with self.assertRaises(CapacityError):
            r.Search(t.Space([t.Config(backend="flash")])).plan(call.program)
        with self.assertRaises(InvalidIR):
            r.Search(t.Space([t.Config()], key=["absent"])).plan(call.program)

    def test_precision_screen(self):
        p = r.Program(r.Shape([4]), r.Operation("moments"))
        x = np.array([2.**24, -2.**24, 1., 1.], dtype="f4")
        call = p.bind(x)
        narrow = p.config(fold_warps=1)
        wide = replace(narrow, fold_wide=True)
        policy = t.Policy(tolerance=rv64.Tolerance(atol=1.e-6, rtol=1.e-6))
        search = r.Search(t.Space((narrow, wide), policy=policy))
        report = r.screen(call, search)
        self.assertEqual(report.passed, (1,))
        self.assertEqual(report.best, 1)
        self.assertEqual(report.narrow().space.configs, (wide,))
        self.assertEqual(report.narrow().space.baseline, 0)
        self.assertTrue(report.trials[0].check.witnesses)
        self.assertTrue(report.trials[1].passed)
        self.assertEqual(len(report.digest()), 64)
        self.assertEqual(report.compared_bytes, 2*p.output_bytes)
        self.assertEqual(report.work, sum(trial.cost.work for trial in report.trials))
        with self.assertRaisesRegex(InvalidIR, "replay work"):
            r.screen(call, search, work=report.work-1)
        with self.assertRaisesRegex(InvalidIR, "compared bytes"):
            r.screen(call, search, compared_bytes=report.compared_bytes-1)
        with self.assertRaisesRegex(InvalidIR, "cooperative"):
            r.screen(call, r.Search(t.Space([t.Config()])))
        none = r.screen(call, r.Search(t.Space([narrow], policy=policy)))
        self.assertIsNone(none.best)
        with self.assertRaisesRegex(InvalidIR, "no common"):
            none.narrow()

    def test_tuning_report(self):
        call = fixture(*OPERATIONS[-1])
        config = call.program.config()
        analysis = r.Search(t.Space([config])).plan(call.program)
        design = analysis.groups[0].design
        with TemporaryDirectory() as temp:
            source = Path(temp, "input.py")
            request = Path(temp, "design.json")
            source.write_text(design.kernel.source.code)
            design.request.write(request)
            data = command("explain", source, request, 0, "--format", "rows")
        self.assertEqual(data, t.Rows.inspect(r.lower(call.program, 0)).describe())


class CLI(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.request = self.root/"row.json"
        self.inputs = self.root/"input"
        self.call = fixture(*OPERATIONS[-1])
        r.write_request(self.request, self.call.program)
        write_checkpoint(self.inputs, self.call.inputs)
        self.data = (self.request, "--inputs", self.inputs)

    def test_roundtrip(self):
        p = self.call.program
        self.assertEqual(r.read_request(self.request, expected_sha256=p.digest()), p)
        self.assertEqual(r.read_call(p, self.inputs, expected_sha256=self.call.digest()).digest(),
                         self.call.digest())
        with self.assertRaises(FileExistsError):
            r.write_request(self.request, p)
        record = r.request(p)
        record["offsets"] = list(SHAPE.offsets)
        del record["lengths"]
        self.assertEqual(r.parse(encode_json(record)), p)
        for extra in ({"lengths": []}, {"limits": {"rows": 1}}, {"other": 1},
                      {"format": "future"}, {"operation": {}}, {"operation": {"kind": "bad"}},
                      {"operation": {"kind": "inverse_cdf", "k": None}}):
            with self.assertRaises(InvalidIR):
                r.parse(encode_json({**record, **extra}))
        with self.assertRaises(InvalidIR):
            r.parse(b'{"format":1,"format":1}')
        with self.assertRaises(InvalidIR):
            r.read_request(self.request, expected_sha256="0"*64)

    def test_cli_host(self):
        p = self.call.program
        actual = dispatch("plan", self.request, "--program-sha256", p.digest())
        self.assertEqual(actual["program_sha256"], p.digest())
        data = dispatch("route", self.request, "--offset", 4)
        self.assertEqual(data["row"], 3)
        self.assertIsNone(dispatch("route", self.request, "--cell", 0, 0, 0)["offset"])
        report = dispatch("explain", self.request)
        self.assertGreater(report["shift_words"], 0)
        for mode in ("reference", "simulate"):
            output = self.root/mode
            result = dispatch(mode, *self.data, "--call-sha256", self.call.digest(), "-o", output)
            self.assertTrue(result["verification"]["exact"])
            audit = dispatch("verify", *self.data, "--results", output)
            self.assertEqual(audit["comparisons"], result["verification"]["comparisons"])
            self.assertTrue(all(c.exact for c in r.verify(self.call, output)))

    def test_external_rejection(self):
        output = self.root/"bad"
        result = r.simulate(self.call)
        wanted = result.outputs["selected"].type
        write_checkpoint(output, {**result.outputs, "selected": Tensor.splat(wanted, -1)})
        report = dispatch("verify", *self.data, "--results", output, "--atol", 50000, expected=3)
        self.assertEqual(report["outcome"], "mismatch")
        self.assertRegex(dispatch("verify", *self.data, "--results", self.inputs, expected=1),
                         "lacks key|unexpected checkpoint|names differ")
        empty = self.root/"empty"
        self.assertIn("pinned", dispatch("reference", *self.data, "--call-sha256", "a"*64,
                                         "-o", empty, expected=1))
        self.assertFalse(empty.exists())
        for key, value in (("--atol", "-1"), ("--rtol", "nan")):
            self.assertIn("finite", dispatch("simulate", *self.data, "-o", empty, key, value, expected=1))
            self.assertFalse(empty.exists())

    def test_config_and_measurement(self):
        cfg = self.call.program.config(fold_warps=2)
        config = self.root/"choice"
        config.write_bytes(encode_json(cfg.describe()))
        report = dispatch("explain", self.request, "--config", config)
        self.assertGreater(report["blocked_warps"], 0)
        space = self.root/"space"
        space.write_bytes(encode_json(t.Space([cfg]).describe()))
        result = dispatch("reserve", self.request, "--space", space)
        self.assertEqual(result["calibration"]["calibration_reservation"]["builds"], 1)
        accepted = self.root/"accepted"
        report = dispatch("screen", *self.data, "--space", space, "--accepted", accepted)
        self.assertEqual(report["screen"]["passed"], [0])
        self.assertEqual(t.Space.parse(decode_json(accepted.read_bytes())).configs, (cfg,))
        self.assertIn("representative", dispatch("reserve", self.request, "--space", space,
                                                 "--representatives", "0", expected=1))
