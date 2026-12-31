# SPDX-License-Identifier: Apache-2.0
"""CLI evidence for spatial schedules and a linked adjoint triple."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import dumps
from test_conv import build
import test_tile_cli


class Commands(unittest.TestCase):
    invoke = test_tile_cli.Commands.invoke

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.graph = self.root / "convolution.json"
        graph, args = build(shape=(1, 2, 3, 3), filters=2)
        self.y, self.dx, self.dw, self.db = graph.outputs
        self.graph.write_bytes(dumps(graph))
        self.inputs = self.root / "args"
        self.inputs.mkdir()
        for name, tensor in args.items():
            (self.inputs / (name+".bin")).write_bytes(tensor.data)
        self.options = ("--warp-shape", "1x1", "--staging", "both", "--producer-warps", 1, "--slots", 2)

    def cmd(self, action, *params, feed=False, expected=0):
        options = ("--inputs", self.inputs) if feed else ()
        return self.invoke("conv", action, self.graph, *self.options, *options, *params, expected=expected)

    def test_plan(self):
        plan = json.loads(self.invoke("plan", self.graph, "--conv", *self.options))
        self.assertEqual(plan["backend"], "conv")
        self.assertEqual(self.cmd("ir").count("implicit.conv2d"), 3)
        search = json.loads(self.cmd("search", "--node", self.y))
        self.assertEqual(search["isolated_candidates"][0]["cost"], search["selected"]["cost"])
        self.assertIn(search["selected"], [s.get("conv_ir") for s in plan["stages"]])
        self.assertIn("choose", self.cmd("search", expected=1))
        self.assertIn("select one", self.cmd("search", "--mx", expected=1))
        bad = self.invoke("plan", self.graph, "--conv-order", "outer", expected=1)
        self.assertIn("requires --conv", bad)

    def test_sweep(self):
        record = json.loads(self.invoke("prune", self.graph, "--conv", "--widths", 8, 16,
                                        "--conv-orders", "spatial", "outer", "--staging-modes", "left", "both"))
        self.assertEqual(len(record["design"]["variants"]), 8)
        self.assertTrue(all(v["products"] == 3 for v in record["predictions"]))
        bad = self.invoke("prune", self.graph, "--conv", "--conv-orders", "outer",
                          "--conv-order", "outer", expected=1)
        self.assertIn("conflicts", bad)
        self.assertIn("requires", self.invoke("prune", self.graph, "--conv-orders", "outer", expected=1))

    def test_routes(self):
        args = "--node", self.y, "--point", "0,0,0,0"
        result = json.loads(self.cmd("route", *args))
        self.assertEqual(result["valid_depth"], 1)
        self.assertIsNone(result["contributions"][0]["edge"])
        target = json.loads(self.cmd("destination", *args))
        self.assertEqual(target["destination"], result["destination"])
        task = json.loads(self.cmd("item", "--node", self.y, "--index", target["task"]["item"]))
        self.assertEqual(task, target["task"])
        edge = json.loads(self.cmd("edge", *args, "--link", self.dx, "--link", self.dw, "--k", 3))
        self.assertEqual(set(edge["stages"]), {self.y, self.dx, self.dw})
        self.assertIn("padding", self.cmd("edge", *args, "--link", self.dx, "--k", 0, expected=1))
        self.assertIn("indices", self.cmd("route", "--node", self.y, "--point", "2,3", expected=1))
        info = json.loads(self.cmd("input", "--node", self.y, "--lane", 0, "--operand", "left",
                                   "--register", 12, "--slot", 0))
        self.assertEqual(info["operand"], "w")
        self.assertEqual(info["byte"], 0)
        masked = json.loads(self.cmd("input", "--node", self.y, "--lane", 0, "--operand", "left",
                                     "--register", 10, "--slot", 0))
        self.assertIsNone(masked["byte"])

    def test_traffic(self):
        streams = self.cmd("requests", "--node", self.dx, "--global-only")
        self.assertTrue(list(map(json.loads, streams.splitlines())))
        info = json.loads(self.cmd("locality", "--node", self.dw, "--sets", 4, "--ways", 2))
        result = json.loads(self.cmd("search", "--node", self.dw))
        self.assertEqual(info["read_bytes"], result["selected"]["cost"]["global_bytes"])
        self.assertIn("limit", self.cmd("requests", "--node", self.dx, "--request-limit", 1, expected=1))

    def test_physical(self):
        replay = json.loads(self.cmd("simulate", feed=True))
        self.assertEqual(len(replay["stages"]), 3)
        self.assertEqual(replay["ordered_folds"], [self.db])
        snap = json.loads(self.cmd("capture", "--node", self.y, "--lane", 0, feed=True))
        self.assertEqual(len(snap["left"]), 1)
        self.assertIn("f10", snap["left"][0]["registers"])
        self.assertIn("WMMA", self.cmd("simulate", "--matrix-limit", 1, feed=True, expected=1))
        self.assertIn("arena", self.cmd("capture", "--node", self.y,
                                        "--arena-limit", 1, feed=True, expected=1))
        data = json.loads(self.cmd("duality", "--node", self.y, "--dw", self.dw, "--dx", self.dx, feed=True))
        self.assertTrue(data["passed"])
        self.assertTrue(data["audit"]["exact"])
        self.assertEqual(len(data["audit"]["convolution_groups"]), 2)
        self.assertIn("budget", self.cmd("duality", "--group-limit", 1, feed=True, expected=1))
