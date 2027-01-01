# SPDX-License-Identifier: Apache-2.0
"""Exercise cooperative fold diagnostics through the public command-line parser."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import dumps
from aigpu_cc.rv64.cli import main
from test_fold import graph, values


class Commands(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.inputs = self.root/"inputs"
        self.inputs.mkdir()
        self.path = self.root/"source.json"
        self.source("sum")

    def source(self, kind, **opts):
        g = graph(kind, shape=(3, 27), **opts)
        value = values(g, np.arange(81).reshape(3, 27))
        self.path.write_bytes(dumps(g))
        (self.inputs/"x.bin").write_bytes(value.data)

    def invoke(self, *args, fail=False):
        stdout = StringIO()
        stderr = StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = main(list(map(str, args)))
        if fail:
            self.assertEqual(result, 1, stdout.getvalue())
            self.assertFalse(stdout.getvalue())
            self.assertTrue(stderr.getvalue())
            return stderr.getvalue()
        self.assertEqual(result, 0, stderr.getvalue())
        self.assertFalse(stderr.getvalue())
        return stdout.getvalue()

    def fold(self, command, *args, fail=False):
        return self.invoke("fold", command, self.path, *args, fail=fail)

    def test_plan_and_assembly(self):
        flags = ["--fold-warps", 2, "--fold-chunk", 4, "--fold-wide", "--fold-min-width", 12]
        ir = self.fold("ir", *flags)
        self.assertIn("precision=fp64", ir)
        self.assertIn("team.xor 1", ir)
        plan = json.loads(self.invoke("plan", self.path, "--fold", *flags))
        details = json.loads(self.fold("plan", *flags))
        self.assertEqual(plan["stages"][0]["fold_ir"], details)
        self.assertEqual(details["shuffle_sites"], 8)
        path = self.root/"device.cpp"
        self.invoke("emit", self.path, "--fold", *flags, "-o", path)
        self.assertIn("using Value = double", path.read_text())
        self.assertIn("require --fold", self.invoke("plan", self.path, *flags, fail=True))
        self.assertIn("eligible", self.fold("plan", "--fold-min-width", 28, fail=True))
        self.assertIn("local bytes", self.fold("plan", "--fold-local-bytes", 15, *flags, fail=True))

    def test_reader_and_writer(self):
        args = ("--fold-warps", 1, "--fold-chunk", 2)
        by_index = json.loads(self.fold("route", *args, "--index", 2, 21))
        by_row = json.loads(self.fold("route", *args, "--row", 2, "--position", 21))
        self.assertEqual(by_row, by_index)
        self.assertEqual(by_row["reader"]["visit"], 3)
        self.assertEqual(by_row["reader"]["task"]["worker"], 2)
        task = json.loads(self.fold("task", *args, "--item", 16))
        self.assertEqual(task, by_row["writer"])
        self.assertIn("reader", self.fold("route", *args, "--index", 2, 0))
        self.assertIn("choose", self.fold("route", "--row", 0, "--index", 2, 0, fail=True))
        self.assertIn("provide", self.fold("route", "--position", 0, fail=True))

    def test_memory(self):
        args = ("--fold-warps", 2, "--first", 1, "--count", 1)
        trace = [json.loads(line) for line in self.fold("requests", *args).splitlines()]
        self.assertEqual(trace[-1]["direction"], "global_store")
        self.assertEqual(trace[-1]["lane_mask"], 1)
        self.assertEqual(sum(t["direction"] == "local_write" for t in trace), 2)
        cache = json.loads(self.fold("locality", *args, "--global-only", "--sets", 8))
        self.assertFalse(cache["local"])
        self.assertEqual(cache["read_bytes"], 27*4)
        self.assertEqual(cache["cache_model"]["sets"], 8)
        self.assertIn("budget", self.fold("requests", "--request-limit", 2, fail=True))
        self.assertIn("only", self.fold("requests", "--inputs", self.inputs, fail=True))
        self.source("min")
        self.assertIn("require", self.fold("locality", fail=True))
        winner = json.loads(self.fold("locality", "--inputs", self.inputs))
        self.assertEqual(winner["read_bytes"], 3*28*4)
        self.assertIn("arena", self.fold("requests", "--inputs", self.inputs, "--arena-limit", 7, fail=True))

    def test_capture(self):
        self.source("topk_indices", k=4, largest=False)
        args = ("--inputs", self.inputs, "--fold-warps", 2)
        trace = json.loads(self.fold("capture", *args, "--row", 1, "--iteration", 3, "--packet-cells", 16))
        self.assertEqual(trace["trace"]["steps"][-1]["indices"], [3])
        full = json.loads(self.fold("simulate", *args))
        self.assertEqual(full["reference"], "scheduled-fold-replay")
        self.assertEqual(full["output_sha256"]["result"], trace["receipt"]["result_sha256"])
        self.assertIn("pass", self.fold("capture", *args, "--row", 1, "--iteration", 4, fail=True))
        self.assertIn("work", self.fold("simulate", *args, "--replay-work", 81, fail=True))
        self.assertIn("floating", self.fold("exact", *args, "--row", 0, fail=True))

    def test_calibration(self):
        args = ("--inputs", self.inputs)
        row = json.loads(self.fold("exact", *args, "--row", 2))
        self.assertEqual(row["numerator"]//row["denominator"], sum(range(54, 81)))
        sweep = json.loads(self.fold("calibrate", *args, "--chunks", 1, 4))
        assessment = json.loads(self.fold("assess", *args, "--ulps", 1, "--signed-zero"))
        self.assertTrue(assessment["passed"])
        self.assertEqual(assessment["checks"][0]["input_sha256"], row["sample_sha256"])
        self.assertEqual(assessment["checks"][0]["reference_sha256"],
                         sweep["baselines"][0]["output_sha256"])
        self.assertEqual(len(sweep["trials"]), 8)
        self.assertTrue(sweep["passed"])
        self.assertIn("work", self.fold("calibrate", *args, "--study-work", 1, fail=True))
        self.assertIn("choose", self.fold("calibrate", *args, "--fold-wide", "--precision", "fp64", fail=True))
        self.assertIn("choose", self.fold("calibrate", *args, "--fold-chunk", 1, "--chunks", 1, 2, fail=True))
        one = json.loads(self.fold("calibrate", *args, "--fold-wide", "--fold-warps", 1, "--fold-chunk", 2))
        self.assertEqual(len(one["trials"]), 1)
        self.assertEqual(one["trials"][0]["precision"], "fp64")

    def test_measurement_grid(self):
        args = ["prune", self.path, "--fold", "--widths", 32, 64, "--fold-teams", 4,
                "--fold-precisions", "fp32", "fp64", "--fold-chunks", 1, 4]
        record = json.loads(self.invoke(*args))
        self.assertEqual(len(record["predictions"]), 8)
        self.assertEqual({o["fold"]["warps"] for o in record["design"]["variants"]}, {4})
        self.assertIn("conflicts", self.invoke(*args, "--fold-warps", 2, fail=True))
        self.assertIn("conflicts", self.invoke(*args, "--fold-wide", fail=True))
        self.assertIn("require", self.invoke("prune", self.path, "--fold-chunks", 1, fail=True))


if __name__ == "__main__":
    unittest.main()
