# SPDX-License-Identifier: Apache-2.0
"""Exercise cooperative compiler diagnostics without a build toolchain or device."""

from contextlib import redirect_stdout, redirect_stderr
from io import BytesIO, StringIO, TextIOWrapper
import json
from pathlib import Path
import tempfile
import unittest

from aigpu_cc.ir import dumps
from aigpu_cc.rv64.cli import main
from test_rv64 import projection
from test_tile import suite


class Commands(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        graph, inputs = projection()
        self.graph = self.root / "projection.json"
        self.graph.write_bytes(dumps(graph))
        self.inputs = self.root / "inputs"
        self.inputs.mkdir()
        for name, value in inputs.items():
            (self.inputs / f"{name}.bin").write_bytes(value.data)
        self.source = ["--tile", "2x1x2x1x3", "--slots", "2", "--tile-order", "grouped",
                       "--group-rows", "3", "--layout-policy", "auto"]

    def invoke(self, *args, expected=0):
        output = BytesIO()
        errors = StringIO()
        with TextIOWrapper(output, encoding="utf-8", write_through=True) as stdout:
            with redirect_stdout(stdout), redirect_stderr(errors):
                status = main([str(s) for s in args])
            data = output.getvalue().decode("ascii")
        self.assertEqual(status, expected, errors.getvalue() + data[:1000])
        if expected:
            self.assertEqual(data, "")
            return errors.getvalue()
        return data

    def tiles(self, command, *args, **kwargs):
        return self.invoke("tiles", command, self.graph, *self.source, *args, **kwargs)

    def test_plan(self):
        raw = self.invoke("plan", self.graph, "--shared", *self.source)
        result = json.loads(raw)
        self.assertEqual(result["backend"], "shared-matmul")
        self.assertEqual(result["stages"][0]["pipeline"]["steps"], 2)
        self.assertEqual(result["stages"][0]["block"], 16)
        self.assertNotIn("tile_ir", result["stages"][1])
        out = self.root / "kernel.cpp"
        self.invoke("emit", self.graph, "--shared", *self.source, "-o", out)
        self.assertIn("__local_mem()", out.read_text())
        self.assertIn("tile.contract", self.tiles("ir"))
        self.assertEqual(json.loads(self.tiles("search"))["enumerated"], 1)
        window = json.loads(self.tiles("window", "--ordinal", 0, "--step", 1))
        self.assertEqual(window["slot"], 1)
        route = json.loads(self.tiles("route", "--point", "2,3", "--k-count", "4"))
        self.assertEqual(route["target"]["output_byte"], 44)
        self.assertEqual(len(route["terms"]), 4)
        item = json.loads(self.tiles("item", "--index", 3))
        self.assertEqual([o["coordinates"] for o in item["destinations"]], [[0, 3], [2, 3]])
        summary = json.loads(self.tiles("replay", "--inputs", self.inputs))
        self.assertEqual(summary["execution"], "cpu-tile-replay")
        self.assertTrue(summary["comparison"]["exact"])
        self.assertNotIn("device_sha256", summary["comparison"])

    def test_requests(self):
        lines = self.tiles("requests", "--count", 1).splitlines()
        requests = [json.loads(line) for line in lines]
        self.assertTrue(any(r["direction"] == "local_read" for r in requests))
        only = self.tiles("requests", "--count", 1, "--global-only").splitlines()
        self.assertEqual(len(only), sum(r["direction"].startswith("global") for r in requests))
        query = self.tiles("locality", "--sets", "2", "--ways", "1", "--write-allocate")
        report = json.loads(query)
        self.assertEqual(report["cache_model"]["sets"], 2)
        self.assertTrue(report["cache_model"]["write_allocate"])
        ranked = json.loads(self.tiles("orders", "--groups", "2", "3"))["candidates"]
        self.assertEqual(len(ranked), 5)
        self.assertTrue(all(r["complete"] for r in ranked))

    def test_diagnostics_rejections(self):
        for bad in (["--tile", "1x2"], ["--tile", "2x1x2x1x3", "--block", 8],
                    ["--group-rows", 2], ["--shared-limit", 1],
                    ["--tile", "2x1x2x1x3", "--shortlist", 1]):
            self.invoke("plan", self.graph, "--shared", *bad, expected=1)
        err = self.invoke("plan", self.graph, "--slots", 2, expected=1)
        self.assertIn("--shared", err)
        self.tiles("route", "--point", "3", expected=1)
        self.tiles("route", "--point", "10,10", expected=1)
        self.tiles("requests", "--request-limit", 1, expected=1)
        self.tiles("replay", "--inputs", self.inputs, "--replay-work", "5", expected=1)
        self.graph.write_bytes(dumps(suite()[0]))
        self.assertIn("--node", self.tiles("search", expected=1))
        self.assertIn("selected", json.loads(self.tiles("search", "--node", "square")))
        self.tiles("search", "--node", "a0", expected=1)

    def test_static_tuning(self):
        result = self.invoke("prune", self.graph, "--widths", 8, 16, "--grids", 1,
                             "--ring-sizes", 1, 2, "--traversals", "column", "grouped/2",
                             "--compile-count", 3, "--repetitions", 2)
        plan = json.loads(result)
        self.assertEqual(len(plan["design"]["variants"]), 8)
        self.assertEqual(plan["invocations"], 6)
        self.assertEqual(len(plan["rejected"]), 5)
        for args in (("--widths", 8, "--block", 8), ("--traversals", "row/8"),
                     ("--grids", 0), ("--repetitions", -1)):
            self.invoke("prune", self.graph, *args, expected=1)


if __name__ == "__main__":
    unittest.main()
