# SPDX-License-Identifier: Apache-2.0
"""Attention schedule diagnostics and host numerics on serialized TensorIR."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc.ir import dumps, loads
import test_tile_cli
from test_flash import chain, example


class Commands(unittest.TestCase):
    invoke = test_tile_cli.Commands.invoke

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.graph = self.root / "graph.json"
        self.inputs = self.root / "inputs"
        self.inputs.mkdir()
        graph, inputs = example(causal=True)
        self.graph.write_bytes(dumps(graph))
        for name, value in inputs.items():
            (self.inputs / (name+".bin")).write_bytes(value.data)
        self.options = ("--block", 24, "--producer-warps", 1, "--slots", 3,
                        "--kv-tile", 2, "--value-registers", 1, "--query-heads", 2)

    def inspect(self, name, *args):
        return json.loads(self.invoke("flash", name, self.graph, *self.options, *args))

    def host(self, name, *args):
        return self.inspect(name, *args, "--inputs", self.inputs)

    def test_compilation(self):
        plan = json.loads(self.invoke("plan", self.graph, "--flash", *self.options))
        self.assertEqual(plan["backend"], "flash")
        candidates = self.inspect("search", "--node", "context")
        self.assertEqual(candidates["admitted"], 1)
        self.assertEqual(candidates["first"][0]["cost"], plan["stages"][0]["flash_ir"]["cost"])
        balance = self.inspect("balance")
        self.assertEqual(balance["producer_warps"], 1)
        self.assertEqual(balance["unique_scores"], 6*3*7)
        self.assertLess(balance["structural_visibility"], 1.)
        ir = self.invoke("flash", "ir", self.graph, *self.options)
        self.assertIn("shuffle.xor.add.f32 4 2 1", ir)
        self.assertIn("normalize.f64 empty=zero", ir)
        path = self.root / "kernel.cpp"
        self.invoke("emit", self.graph, "--flash", *self.options, "-o", path)
        self.assertEqual(path.read_text().count("vx_shfl_bfly"), 3)

    def test_fusion(self):
        self.graph.write_bytes(dumps(chain()[0]))
        info = json.loads(self.invoke("flash", "fuse", self.graph, "--raw"))
        self.assertEqual(info["matched"][0]["output"], "result")
        self.assertEqual(info["eliminated_score_bytes"], 4*5*6*4)
        graph = loads(self.invoke("flash", "fuse", self.graph, "--graph-only").encode())
        self.assertEqual([n.kind for n in graph.nodes], ["attention"])
        self.assertEqual(graph.nodes[0].options["empty"], "nan")
        self.invoke("plan", self.graph, "--no-flash-fusion", "--flash", expected=1)

    def test_schedule(self):
        self.assertFalse(self.inspect("item", "--index", 16)["consumer"])
        window = self.inspect("window", "--step", 3)
        self.assertEqual(window["keys"], [6, 7])
        self.assertEqual(window["slot"], 0)
        self.assertEqual(window["readers"][0]["structurally_active_keys"], 0)
        epochs = self.inspect("events", "--count", 2)
        self.assertEqual([e["epoch"] for e in epochs["epochs"]], [0, 1])
        route = self.inspect("route", "--key", 6, "--point", "0,5,0,11")
        self.assertTrue(route["structurally_masked"])
        tile = route["task"]["tile"]
        value = route["value"]
        source = self.inspect("local", "--byte", value["cell"]["byte"], "--ordinal", tile, "--step", 3)
        self.assertEqual(value, source)
        self.assertEqual(source["index"], [0, 1, 6, 11])
        self.assertEqual([r["lane"] for r in route["score"]], [*range(8), 0])
        self.assertEqual(self.inspect("item", "--index", route["task"]["item"]), route["task"])
        for name, args in (("events", ("--count", 0)), ("route", ("--key", 0, "--point", "123")),
                           ("route", ("--key", 0, "--point", "0,0,0,13")), ("local", ("--byte", 3)),
                           ("search", ("--node", "wrong")), ("window", ("--step", 4))):
            self.invoke("flash", name, self.graph, *self.options, *args, expected=1)

    def test_locality(self):
        model = self.inspect("locality")
        self.assertTrue(model["complete"])
        self.assertTrue(model["local"])
        lines = self.invoke("flash", "requests", self.graph, *self.options, "--global-only").splitlines()
        self.assertEqual(len(lines), sum(t["requests"] for t in model["global"]))
        self.assertEqual({json.loads(line)["operand"] for line in lines},
                         {"query", "key", "value", "mask", "result"})
        self.invoke("flash", "requests", self.graph, "--request-limit", 2, expected=1)
        self.assertEqual(self.inspect("locality", "--global-only")["local"], [])

    def test_host_models(self):
        simulation = self.host("simulate")
        replay = self.host("replay", "--rtol", "1e-5", "--atol", "3e-7")
        self.assertTrue(replay["comparison"]["passed"])
        self.assertEqual(simulation["output_sha256"]["context"], replay["comparison"]["replay_sha256"])
        self.assertEqual(simulation["attention"][0]["receipt"], replay["receipt"])
        point = ("--point", "0,1,2,4")
        watch = self.host("watch", *point, "--count", 7)
        self.assertEqual(len(watch["observation"]["observations"]), 7)
        report = self.host("sensitivity", *point, "--top", 2)
        self.assertEqual(report["active"]+report["masked"], 7)
        observation = watch["observation"]
        self.assertEqual(report["stored_output"], observation["before_store"])
        self.assertEqual(report["online_output"], observation["observations"][-1]["numerator"]
                         / observation["final_mass"])
        for name, args in (("simulate", ("--attention-elements", 1)), ("replay", ("--attention-work", 1)),
                           ("watch", (*point, "--count", 8)), ("sensitivity", (*point, "--term-limit", 1))):
            self.invoke("flash", name, self.graph, *self.options, "--inputs", self.inputs, *args, expected=1)

    def test_sweep(self):
        axes = ("--widths", 24, "--kv-tiles", 2, 4, "--head-counts", 1, 2,
                "--value-counts", 1, 2, "--producer-counts", 1)
        design = json.loads(self.invoke("prune", self.graph, "--flash", *axes))
        self.assertEqual(len(design["predictions"]), 8)
        for key in ("--kv-tile", "--query-heads", "--value-registers", "--producer-warps"):
            self.invoke("prune", self.graph, "--flash", *axes, key, 1, expected=1)
            self.invoke("plan", self.graph, key, 1, expected=1)
        for args in (("--slots", 4), ("--kv-tile", 7), ("--wmma",), ("--warp-shape", "1x2"),
                     ("--producer-warps", 2), ("--query-heads", 3)):
            self.invoke("plan", self.graph, "--flash", *args, expected=1)


if __name__ == "__main__":
    unittest.main()
