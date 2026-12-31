# SPDX-License-Identifier: Apache-2.0
"""End-to-end command contracts for cooperative normalization."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc.ir import dumps, loads
from test_norm import example
import test_tile_cli


class Commands(unittest.TestCase):
    invoke = test_tile_cli.Commands.invoke

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.graph = self.root / "graph.json"
        self.inputs = self.root / "inputs"
        self.inputs.mkdir()
        graph, inputs = example(shape=(3, 9), fmt="mxfp6_e3m2")
        self.graph.write_bytes(dumps(graph))
        for name, value in inputs.items():
            (self.inputs / (name+".bin")).write_bytes(value.data)
        self.options = ("--block", 32, "--row-warps", 2, "--norm-order", "wide", "--norm-cache", "both")

    def inspect(self, name, *args):
        return json.loads(self.invoke("norm", name, self.graph, *self.options, *args))

    def host(self, name, *args):
        return self.inspect(name, *args, "--inputs", self.inputs)

    def test_plan(self):
        plan = json.loads(self.invoke("plan", self.graph, "--norm", *self.options))
        self.assertEqual(plan["backend"], "norm")
        self.assertEqual(len(plan["stages"]), 1)
        points = self.inspect("search", "--node", "norm_0")["admitted"]
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0]["cost"], plan["stages"][0]["norm_ir"]["cost"])
        ir = self.invoke("norm", "ir", self.graph, *self.options)
        self.assertIn("algorithm wide.f64", ir)
        self.assertIn("pack.mxfp6_e3m2", ir)
        self.assertIn("scales.start 64 pad_zero=43", ir)
        source = self.root / "kernel.cpp"
        self.invoke("emit", self.graph, "--norm", *self.options, "-o", source)
        self.assertEqual(source.read_text().count("vx_shfl_bfly"), 19)

    def test_fusion(self):
        info = json.loads(self.invoke("norm", "fuse", self.graph, "--raw"))
        self.assertEqual(info["eliminated_intermediate_bytes"], 216)
        self.assertEqual(info["added_alignment_bytes"], 43)
        self.assertEqual(info["matches"][0]["removed"], ["sum", "normalized"])
        graph = loads(self.invoke("norm", "fuse", self.graph, "--graph-only",
                                  "--no-residual-fusion", "--no-quant-fusion").encode())
        self.assertEqual([n.kind for n in graph.nodes], ["add", "normalize_apply",
                                                         "block_scale", "block_quantize"])

    def test_roundtrip(self):
        route = self.inspect("route", "--row", 2, "--feature", 5, "--relative")
        self.assertEqual(route["addresses"], "relative")
        self.assertEqual(len(route["stores"]), 2)
        item = self.inspect("item", "--index", 32)
        group = self.inspect("group", "--row", 2, "--index", 0)
        self.assertEqual(group["owner"], item)
        self.assertEqual(group["first_byte"], 14)
        self.assertEqual(self.inspect("local", "--byte", route["cell"]["byte"])["cell"], route["cell"])
        dest = self.inspect("destination", "--byte", 0)
        self.assertEqual(dest["features"], [0, 1])
        self.assertEqual(dest["masks"], [63, 192])
        self.assertEqual(self.inspect("destination", "--byte", 64)["plane"], "scale")

    def test_traffic(self):
        traffic = self.inspect("locality", "--sets", 16, "--ways", 2)
        self.assertEqual(traffic["cache_model"]["sets"], 16)
        self.assertTrue(traffic["complete"])
        lines = self.invoke("norm", "requests", self.graph, *self.options).splitlines()
        observed = sum(t["requests"] for t in traffic["global"]+traffic["local"])
        self.assertEqual(observed, len(lines))
        self.assertEqual(self.inspect("counts")["total"], observed)
        self.assertEqual(traffic["write_bytes"], 67)
        self.assertIn("local_read", {json.loads(line)["direction"] for line in lines})

    def test_host(self):
        data = self.host("simulate")
        self.assertEqual(data["normalization"][0]["values_sha256"], data["output_sha256"]["values"])
        self.assertEqual(data["normalization"][0]["scales_sha256"], data["output_sha256"]["scales"])
        row = self.host("moments", "--row", 2)
        self.assertEqual(row["row"], 2)
        self.assertAlmostEqual(row["mean"], row["fp64_mean"])
        study = self.host("study", "--row", 2, "--all-teams", "--feature", 1)
        self.assertEqual(len(study["trials"]), 12)
        self.assertLess(study["storage_only"]["rms"], study["storage_and_codec"]["rms"])
        self.assertEqual(study["node"], row["node"])

    def test_rejections_and_sweeps(self):
        for cmd, args in (("study", ("--inputs", self.inputs, "--width-limit", 8)),
                          ("simulate", ("--inputs", self.inputs, "--arena-limit", 1)),
                          ("moments", ("--inputs", self.inputs, "--row", 3)),
                          ("route", ("--feature", -1)), ("search", ("--node", "x")),
                          ("group", ("--index", 1)), ("destination", ("--byte", 67)),
                          ("requests", ("--request-limit", 1))):
            self.invoke("norm", cmd, self.graph, *self.options, *args, expected=1)
        axes = ("--widths", 32, 64, "--row-teams", 2, 4, "--norm-caches", "input", "both")
        results = json.loads(self.invoke("prune", self.graph, "--norm", *axes))
        self.assertEqual(len(results["predictions"]), 8)
        for key, value in (("--row-warps", 2), ("--norm-cache", "input")):
            self.invoke("prune", self.graph, "--norm", *axes, key, value, expected=1)
            self.invoke("plan", self.graph, key, value, expected=1)
        self.invoke("plan", self.graph, "--norm", "--row-warps", 8, expected=1)


if __name__ == "__main__":
    unittest.main()
