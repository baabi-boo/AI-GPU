# SPDX-License-Identifier: Apache-2.0
"""CLI boundaries between pure analysis, measured variants and checked bank deployment."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc.ir import dumps, loads
from test_moe_bank import bank_example
import test_tile_cli


class ExpertCommands(unittest.TestCase):
    invoke = test_tile_cli.Commands.invoke

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.graph = self.root / "graph.json"
        graph, cases = bank_example()
        self.graph.write_bytes(dumps(graph))
        self.inputs = self.root / "first"
        self.extra = self.root / "next"
        for folder, data in zip((self.inputs, self.extra), cases):
            folder.mkdir()
            for key, value in data.items():
                (folder / (key+".bin")).write_bytes(value.data)
        self.options = ("--block", 8, "--max-blocks", 1, "--expert-columns", 1,
                        "--hidden-tile", 4, "--token-cache", "local")

    def call(self, name, *args, load=False, expected=0):
        toggle = ("--inputs", self.inputs) if load else ()
        return self.invoke("moe", name, self.graph, *self.options, *toggle, *args, expected=expected)

    def read(self, name, *args):
        return json.loads(self.call(name, *args, load=True))

    def test_compile(self):
        plan = json.loads(self.invoke("plan", self.graph, "--moe", *self.options))
        self.assertEqual(plan["backend"], "moe")
        self.assertEqual(len(plan["stages"]), 1)
        expert = plan["stages"][0]["expert_ir"]
        self.assertIn("route.selected", self.call("ir"))
        self.assertIn("hidden=4", self.call("ir"))
        reports = json.loads(self.call("search"))
        self.assertEqual(reports["selected"], expert)
        self.assertEqual(len(reports["candidates"]), 1)
        self.assertTrue(reports["candidates"][0]["storage"]["cache_tokens"])
        generated = self.root / "compiled.cpp"
        self.invoke("emit", self.graph, "--moe", *self.options, "-o", generated)
        self.assertEqual(generated.read_text().count("__syncthreads()"), 3)
        self.assertIn("expert", generated.read_text())

    def test_chain(self):
        parsed = json.loads(self.invoke("moe", "fuse", self.graph))
        self.assertEqual(parsed["matches"][0]["router"], "selected")
        raw = self.invoke("moe", "fuse", self.graph, "--graph-only", "--external-routes",
                          "--separate-skip", "--raw")
        unfused = loads(raw.encode())
        self.assertEqual(unfused.nodes[-2].kind, "expert_mlp")
        self.assertEqual(unfused.nodes[-1].kind, "add")

    def test_provenance(self):
        route = self.read("route", "--token", 1)
        self.assertEqual([c["expert"] for c in route["routes"]], [2, 4])
        value = self.read("value", "--token", 1, "--column", 8, "--feature", 6)
        destination = json.loads(self.call("destination", "--token", 1, "--column", 8))
        self.assertEqual(destination["owner"]["item"], value["item"])
        owner = json.loads(self.call("item", "--index", value["item"]))
        self.assertEqual(owner["token"], 1)
        self.assertEqual(owner["columns"], [8])
        self.assertEqual(json.loads(self.call("local", "--byte", 0))["cell"]["region"], "experts")
        self.assertEqual(self.read("balance")["active"], 3)
        self.assertEqual(self.read("simulate")["experts"][0]["receipt"]["stores"], 18)

    def test_requests(self):
        report = self.read("locality", "--sets", 2, "--ways", 2)
        self.assertEqual(report["read_bytes"] > 0, True)
        opts = ("--first", 1, "--count", 1)
        size = json.loads(self.call("counts", *opts))["total"]
        actual = self.call("requests", *opts, "--request-limit", size, load=True)
        entries = list(map(json.loads, actual.splitlines()))
        self.assertEqual(len(entries), size)
        self.assertEqual({v["tile"] for v in entries}, {1})
        self.assertIn("limit", self.call("requests", *opts, "--request-limit", size-1,
                                         load=True, expected=1))

    def test_select(self):
        args = ("--extra-inputs", self.extra, "--constant-bytes", 1024)
        report = self.read("compact", *args)
        self.assertEqual(report["bank"]["resident_ids"], [2, 4, 7])
        signature = report["selection_sha256"]
        value = self.call("compact", *args, "--sha256", signature, "--graph-only", load=True)
        g = loads(value.encode())
        self.assertTrue(g.nodes[0].options["mapped"])
        self.assertEqual(g.types["up"].shape[0], 3)
        self.assertIn("digest", self.call("compact", *args, "--sha256", "0"*64, load=True, expected=1))
        self.assertIn("budget", self.call("compact", "--constant-bytes", 64, load=True, expected=1))

    def test_placement(self):
        args = ("--extra-inputs", self.extra, "--constant-bytes", 1024,
                "--candidate-limit", 6, "--sets", 4, "--ways", 1, "--line-bytes", 32)
        result = self.read("place", *args)
        self.assertEqual(len(result["placement"]["trials"]), 6)
        self.assertTrue(result["placement"]["exhaustive"])
        self.assertGreaterEqual(result["placement"]["read_misses_saved"], 0)
        self.assertIn("placement", self.call("place", *args, "--trace-limit", 1, load=True, expected=1))

    def test_sweep(self):
        opts = ("--moe", "--hidden-tiles", 2, 5, "--column-counts", 1, 2,
                "--token-caches", "local", "stream")
        report = json.loads(self.invoke("prune", self.graph, *opts))
        self.assertEqual(len(report["predictions"]), 8)
        self.assertEqual(len(report["measure"]), 4)
        for other in (("--hidden-tile", 2), ("--expert-columns", 1), ("--token-cache", "local")):
            self.assertIn("conflicts", self.invoke("prune", self.graph, *opts, *other, expected=1))
        for other in (("--moe", "--slots", 1), ("--token-cache", "local"), ("--external-routes",),
                      ("--moe", "--wmma"), ("--moe", "--hidden-tile", -1), ("--moe", "--expert-columns", 9)):
            self.assertIn("aigpu-cc-rv64", self.invoke("plan", self.graph, *other, expected=1))


if __name__ == "__main__":
    unittest.main()
