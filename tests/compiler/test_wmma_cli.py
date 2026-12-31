# SPDX-License-Identifier: Apache-2.0
"""Diagnostics and admission controls for dense Vortex matrix lowering."""

import json
import unittest

from aigpu_cc.ir import dumps
import test_tile_cli
from test_wmma import suite


class Commands(unittest.TestCase):
    invoke = test_tile_cli.Commands.invoke

    def setUp(self):
        test_tile_cli.Commands.setUp(self)
        self.source = ["--warp-shape", "1x2", "--producer-warps", 1, "--slots", 2,
                       "--tile-order", "snake", "--staging", "both"]

    def inspect(self, mode, *args):
        raw = self.invoke("wmma", mode, self.graph, *self.source, *args)
        return json.loads(raw)

    def test_word_and_fragment(self):
        decoded = json.loads(self.invoke("wmma", "decode", "--word", "0408880b", "--expand"))
        self.assertEqual(decoded["input"], "i8")
        self.assertEqual(len(decoded["microtiles"]), 32)
        bf16 = json.loads(self.invoke("wmma", "decode", "--format", "bf16"))
        self.assertEqual(bf16["word"], "0x0401800b")
        self.assertEqual(bf16["accumulator"], "fp32")
        args = ("wmma", "fragment", "--role", "right", "--format", "u8")
        table = json.loads(self.invoke(*args, "--pieces"))
        self.assertEqual(len(table["pieces"]), 256)
        item = json.loads(self.invoke(*args, "--point", "8,3"))
        self.assertIn(item, table["pieces"])
        self.assertEqual(item["column"], 3)
        for word in ("-", "100000000", "-0", "0x1010", "ffffffff", "0418880b"):
            self.invoke("wmma", "decode", "--word", word, expected=1)
        for point in ("8:3", "1,8", "32,0", "٣,١"):
            self.invoke(*args, "--point", point, expected=1)

    def test_plan(self):
        plan = json.loads(self.invoke("plan", self.graph, "--wmma", *self.source))
        self.assertEqual(plan["backend"], "wmma")
        self.assertEqual(plan["stages"][0]["block"], 24)
        program = plan["stages"][0]["simt_ir"]
        self.assertEqual(program["instruction"]["input"], "i8")
        self.assertEqual(program["warp_schedule"]["loop"][0]["action"], "copy")
        self.assertNotIn("simt_ir", plan["stages"][1])
        self.assertIn("wmma_sync", self.invoke("wmma", "ir", self.graph, *self.source))
        path = self.root / "device.cpp"
        self.invoke("emit", self.graph, "--wmma", *self.source, "-o", path)
        self.assertIn(".insn r 11, 0, 2", path.read_text())
        self.assertEqual(self.inspect("search")["selected"]["grid"]["producer_warps"], 1)
        self.assertEqual(self.inspect("balance")["spread"]["useful_macs"]["total"], 60)
        region = self.inspect("window")
        self.assertEqual(region["tile"]["height"], 3)
        self.assertTrue(region["assignment"]["specialized"])
        self.assertEqual(len(region["warps"]), 2)
        producer = self.inspect("item", "--index", 16)
        self.assertFalse(producer["consumer"])
        self.assertFalse(producer["destinations"])

    def test_routes(self):
        report = self.inspect("route", "--point", "2,3", "--k-start", 1, "--k-count", 3)
        self.assertEqual(report["destination"]["output_byte"], 44)
        terms = report["terms"]
        self.assertEqual([term["k"] for term in terms], [1, 2, 3])
        entry = terms[0]["left"]
        location = self.inspect("local", "--byte", entry["local_byte"])
        self.assertEqual(location["writer_thread"], entry["loader_thread"])
        lane = entry["register"]
        origin = self.inspect("source", "--role", "left", "--lane", lane["lane"],
                              "--fpr", lane["physical"], "--slot", lane["slot"])
        self.assertEqual(origin, entry)
        global_lines = self.invoke("wmma", "requests", self.graph, *self.source,
                                   "--global-only").splitlines()
        records = [json.loads(line) for line in global_lines]
        self.assertTrue(records)
        self.assertTrue(all(r["direction"].startswith("global") for r in records))
        self.assertTrue(self.inspect("locality")["complete"])

    def test_explicit_replay(self):
        record = self.inspect("replay", "--inputs", self.inputs)
        self.assertTrue(record["comparison"]["exact"])
        self.assertNotIn("device_sha256", record["comparison"])
        self.assertEqual(record["traffic"]["matrix_ops"], 2)
        images = self.inspect("registers", "--inputs", self.inputs, "--lane", 0)
        self.assertEqual(images["execution"], "cpu-wmma-replay")
        self.assertEqual(len(images["result"]), 1)
        self.assertTrue(all(value == "0x00000000" for value in images["prior"][0]["registers"].values()))
        self.assertIn("0x0000001e", images["result"][0]["registers"].values())
        dot = self.inspect("dot", "--inputs", self.inputs, "--point", "0,3", "--terms")
        self.assertEqual(dot["exact_dot"]["numerator"], "30")
        self.assertEqual(dot["terms"], 5)
        self.assertEqual(dot["bias"], 2)
        self.assertEqual(dot["result"], 32)
        self.assertEqual(dot["contributions"][-1]["subtotal"], 30)

    def test_rejections(self):
        for args in (("--shared",), ("--warp-shape", "1"), ("--warp-shape", "1x3", "--block", 8),
                     ("--producer-warps", 2), ("--tile", "1x1x1x1x1"), ("--shortlist", 1),
                     ("--layout-policy", "linear"), ("--staging", "direct", "--slots", 1),
                     ("--staging", "direct", "--producer-warps", 1)):
            self.invoke("plan", self.graph, "--wmma", *args, expected=1)
        self.invoke("plan", self.graph, "--staging", "direct", expected=1)
        for mode, arguments in (
                ("route", ["--point", "1"]),
                ("route", ["--point", "1,2", "--term-limit", 1]),
                ("requests", ["--request-limit", 1]),
                ("registers", ["--inputs", self.inputs, "--warp", 2]),
                ("replay", ["--inputs", self.inputs, "--output-limit", 3]),
                ("window", ["--ordinal", 1]),
                ("local", ["--byte", 1])):
            self.invoke("wmma", mode, self.graph, *self.source, *arguments, expected=1)
        graph, _ = suite()
        self.graph.write_bytes(dumps(graph))
        error = self.invoke("wmma", "window", self.graph, expected=1)
        self.assertIn("--node", error)
        self.assertEqual(self.inspect("window", "--node", "out0")["node"], "out0")

    def test_tuning_axes(self):
        common = ["prune", self.graph, "--wmma", "--block", 24, "--producer-counts", 0, 1]
        chosen = json.loads(self.invoke(*common, "--staging-modes", "left", "both"))
        self.assertEqual(len(chosen["predictions"]), 4)
        self.assertTrue(chosen["measure"])
        self.invoke(*common, "--producer-warps", 1, expected=1)
        self.invoke(*common, "--warp-shape", "1x3", expected=1)
        self.invoke(*common, "--staging", "left", "--staging-modes", "right", expected=1)

    def test_producer_admission_uses_requested_widths(self):
        args = ["prune", self.graph, "--wmma", "--producer-warps", 2, "--staging", "both"]
        record = json.loads(self.invoke(*args, "--widths", 24, 32))
        self.assertEqual([v["block"] for v in record["design"]["variants"]], [24, 32])
        self.assertEqual(len(record["predictions"]), 2)
        for widths in ((16, 24), (24, 16)):
            error = self.invoke(*args, "--widths", *widths, expected=1)
            self.assertIn("at least one warp", error)
        conflict = self.invoke(*args, "--block", 16, "--widths", 24, 32, expected=1)
        self.assertIn("conflicts with --block", conflict)
