# SPDX-License-Identifier: Apache-2.0
"""Inspect, assess and prune one cooperative scan through the public RV64 CLI."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import dumps
from test_fold_cli import Commands as _Commands
from test_scan import build, operands, problem
from test_scan_simx import mixed


class ScanCommands(unittest.TestCase):
    invoke = _Commands.invoke

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.inputs = self.root/"args"
        self.inputs.mkdir()
        self.path = self.root/"source.json"
        g = build(27, batch=3, reverse=True)
        p = problem(g)
        self.path.write_bytes(dumps(g))
        items = operands(p, np.arange(81).reshape(3, 27), np.arange(27)[None, :] == 20, [3, 5, 7])
        for name, t in zip(p.operation.inputs, items, strict=True):
            (self.inputs/f"{name}.bin").write_bytes(t.data)

    def scan(self, name, *args, fail=False):
        return self.invoke("scan", name, self.path, *args, fail=fail)

    def test_schedule(self):
        flags = ["--scan-chunk", 2, "--scan-wide", "--scan-min-width", 17]
        listing = self.scan("ir", *flags)
        self.assertIn("fp64 reverse inclusive", listing)
        self.assertIn("prefix.join shift_up=4 words=3", listing)
        details = json.loads(self.scan("plan", *flags))
        self.assertEqual(details["grid"]["waves"], 2)
        plan = json.loads(self.invoke("plan", self.path, "--scan", *flags))
        self.assertEqual(plan["stages"][0]["scan_ir"], details)
        source = self.root/"prefix.cpp"
        self.invoke("emit", self.path, "--scan", *flags, "-o", source)
        self.assertIn("using Value = double", source.read_text())
        self.assertIn("require --scan", self.invoke("plan", self.path, *flags, fail=True))
        self.assertIn("eligible", self.scan("plan", "--scan-min-width", 28, fail=True))
        self.assertIn("power", self.scan("plan", "--scan-chunk", 3, fail=True))
        g, _ = mixed(15, ("fp32",))
        self.path.write_bytes(dumps(g))
        self.assertIn("choose a scan", self.scan("plan", fail=True))
        self.assertIn("cumsum", self.scan("plan", "--node", g.outputs[-1]))

    def test_assignment(self):
        out = json.loads(self.scan("route", "--scan-chunk", 2, "--index", 1, 5))
        self.assertEqual(out["sample"]["head"], 5)
        self.assertEqual(out["sample"]["output"], 4*(3*5+1))
        self.assertEqual(out["sample"]["step"], 21)
        self.assertEqual(out["visit"], 3)
        self.assertEqual(out["task"]["lane"], 2)
        self.assertEqual(out["task"], json.loads(self.scan("task", "--scan-chunk", 2, "--item", 10)))
        self.scan("task", "--item", 32, fail=True)

    def test_analysis(self):
        flags = ("--scan-chunk", 2, "--first", 1, "--count", 1, "--block", 16)
        packets = [json.loads(line) for line in self.scan("requests", *flags).splitlines()]
        self.assertEqual(packets[0]["lane_mask"], 255)
        self.assertEqual(packets[-1]["direction"], "global_store")
        self.assertEqual(packets[-1]["lane_mask"], 31)
        cache = json.loads(self.scan("locality", *flags, "--sets", 4))
        self.assertEqual(cache["read_bytes"], 5*27+32)
        self.assertEqual(cache["write_bytes"], 4*27)
        self.assertEqual(cache["cache_model"]["sets"], 4)
        self.assertIn("budget", self.scan("requests", "--request-limit", 1, fail=True))

    def test_operands(self):
        opts = ("--inputs", self.inputs, "--scan-chunk", 4)
        trace = json.loads(self.scan("capture", *opts, "--row", 2))
        self.assertEqual(trace["wave"]["producer"], 6)
        self.assertEqual(trace["wave"]["live"], 27)
        self.assertEqual(trace["receipt"]["resets"], 3)
        full = json.loads(self.scan("simulate", *opts))
        self.assertEqual(trace["receipt"]["output_sha256"], full["output_sha256"]["prefix"])
        self.assertIn("arena", self.scan("simulate", *opts, "--arena-limit", 1, fail=True))
        self.scan("capture", *opts, "--row", 1, "--wave", 1, fail=True)
        exact = json.loads(self.scan("exact", *opts, "--row", 1, "--step", 8))
        self.assertEqual(exact["exact"]["units"], sum(range(45, 48)) << 149)
        self.assertIn("limit", self.scan("exact", *opts, "--row", 1, "--step", 8, "--element-limit", 7,
                                         fail=True))

    def test_calibration(self):
        opts = ("--inputs", self.inputs)
        check = json.loads(self.scan("compare", *opts, "--signed-zero", "--allow-infinity"))
        self.assertTrue(check["passed"])
        self.assertEqual(check["elements"], 81)
        study = json.loads(self.scan("calibrate", *opts, "--chunks", 1, 2, 4))
        self.assertEqual(len(study["trials"]), 6)
        self.assertTrue(study["passed"])
        self.assertEqual(study["trials"][0]["output_sha256"], check["output_sha256"])
        one = json.loads(self.scan("calibrate", *opts, "--scan-chunk", 2, "--scan-wide"))
        self.assertEqual(len(one["trials"]), 1)
        self.assertTrue(one["trials"][0]["policy"]["wide"])
        self.assertIn("choose", self.scan("calibrate", *opts, "--scan-wide", "--precision", "fp32", fail=True))
        self.assertIn("choose", self.scan("calibrate", *opts, "--scan-chunk", 1, "--chunks", 1, 2, fail=True))
        self.assertIn("work", self.scan("calibrate", *opts, "--study-work", 2, fail=True))

    def test_measurement(self):
        options = ["prune", self.path, "--scan", "--widths", 16, 24,
                   "--scan-chunks", 1, 8, "--scan-precisions", "fp32", "fp64"]
        results = json.loads(self.invoke(*options))
        self.assertEqual(len(results["predictions"]), 8)
        self.assertEqual({x["scan"]["chunk"] for x in results["design"]["variants"]}, {1, 8})
        self.assertIn("conflict", self.invoke(*options, "--scan-wide", fail=True))
        self.assertIn("conflict", self.invoke(*options, "--scan-chunk", 4, fail=True))
        self.assertIn("require", self.invoke("prune", self.path, "--scan-chunks", 1, fail=True))


del _Commands


if __name__ == "__main__":
    unittest.main()
