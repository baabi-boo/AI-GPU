# SPDX-License-Identifier: Apache-2.0
"""Exercise native planning and scalar map commands without a runtime installation."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import Builder, Tensor, scalar
from aigpu_cc.ir import dumps
from aigpu_cc.rv64.cli import main
from test_scalar_simx import expression


class Commands(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.source = self.path/"graph.json"
        self.operands = self.path/"args"
        self.operands.mkdir()
        self.write(*expression())
        self.args = ["--map-registers", "2", "--map-order", "source", "--map-allocator", "linear"]

    def write(self, graph, args):
        self.source.write_bytes(dumps(graph))
        for name, value in args.items():
            (self.operands/(name+".bin")).write_bytes(value.data)

    def command(self, *args, fails=False):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main([str(x) for x in args])
        if fails:
            self.assertEqual(status, 1)
            self.assertFalse(out.getvalue())
            self.assertTrue(err.getvalue())
            return err.getvalue()
        self.assertEqual(status, 0, err.getvalue())
        self.assertFalse(err.getvalue())
        return out.getvalue()

    def maps(self, mode, *args, fails=False):
        return self.command("maps", mode, self.source, *self.args, *args, fails=fails)

    def test_allocation(self):
        plan = json.loads(self.command("plan", self.source, "--scalar-map", *self.args))
        allocation = json.loads(self.maps("allocation"))
        self.assertEqual(plan["stages"][0]["map_ir"]["chosen"]["cost"], allocation["allocation"]["cost"])
        self.assertIn("fsw", self.maps("ir"))
        self.assertIn("fsgnjn.s", self.maps("ir", "--no-map-peepholes"))
        frontier = json.loads(self.maps("sweep", "--counts", 2, 5, 8))
        self.assertEqual(frontier["pareto_budgets"], [2, 5])
        self.assertEqual(frontier["lowest_traffic"], 5)
        output = self.path/"source.cpp"
        self.command("emit", self.source, "--scalar-map", *self.args, "-o", output)
        self.assertIn("__local_mem()", output.read_text())

    def test_locality(self):
        trace = [json.loads(line) for line in self.maps("requests", "--count", 1).splitlines()]
        self.assertEqual(trace[0]["base"], "src0")
        self.assertEqual(trace[0]["addresses"], [0, 172, 344, 516, 688, 4, 176, 348])
        self.assertEqual(trace[-1]["direction"], "global_store")
        self.assertTrue(any(item["base"] == "scratch" for item in trace))
        cache = json.loads(self.maps("locality", "--sets", 4, "--ways", 2, "--global-only"))
        self.assertEqual(cache["cache_model"]["sets"], 4)
        self.assertEqual(cache["local"], [])
        self.assertEqual(cache["read_bytes"], 4300)
        self.assertIn("budget", self.maps("requests", "--request-limit", 1, fails=True))

    def test_replay(self):
        trace = json.loads(self.maps("capture", "--inputs", self.operands, "--item", 97))
        self.assertEqual(trace["trace"]["coordinate"], [19, 2])
        self.assertEqual(trace["trace"]["thread"], 1)
        result = json.loads(self.maps("simulate", "--inputs", self.operands))
        self.assertEqual(len(result["maps"]), 1)
        self.assertEqual(trace["output_sha256"], result["output_sha256"]["result"])
        self.assertIn("work", self.maps("simulate", "--inputs", self.operands,
                                        "--replay-work", 6000, fails=True))
        self.assertIn("arena exceeds", self.maps("capture", "--inputs", self.operands,
                                                 "--item", 0, "--arena-limit", 1, fails=True))

    def test_prefix(self):
        builder = Builder()
        x = builder.input("x", ())
        f = scalar.Formula.build(1, [("abs", 0), ("square", 1)])
        mid = f.append(builder, x, name="first")
        out = f.append(builder, mid, name="second")
        self.write(builder.finish(out), {"x": Tensor.splat(builder.type(x), -2.)})
        self.assertIn("choose", self.maps("allocation", fails=True))
        capture = json.loads(self.maps("capture", "--inputs", self.operands,
                                       "--node", "second", "--item", 0, "--explicit-maps"))
        self.assertEqual(capture["prefix"]["maps"][0]["name"], "first")
        self.assertEqual(capture["trace"]["samples"][0]["bits"], "40800000")
        self.assertEqual(capture["trace"]["samples"][-1]["bits"], "41800000")

    def test_orphan_switches(self):
        for switches in (self.args, ["--map-min-ops", 1], ["--map-local-bytes", 0],
                         ["--no-map-peepholes"], ["--explicit-maps"]):
            self.assertIn("--scalar-map", self.command("plan", self.source, *switches, fails=True))
        self.assertIn("automatic", self.maps("ir", "--explicit-maps", "--map-min-ops", 3, fails=True))
        self.assertIn("spill", self.maps("ir", "--map-local-bytes", 0, fails=True))
        self.assertIn("region", self.maps("ir", "--explicit-maps", fails=True))


if __name__ == "__main__":
    unittest.main()
