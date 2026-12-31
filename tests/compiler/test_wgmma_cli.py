# SPDX-License-Identifier: Apache-2.0
"""Offline WGMMA diagnostics and native emission using serialized TensorIR."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc.ir import dumps
import test_tile_cli
from test_wgmma import example


class Commands(unittest.TestCase):
    invoke = test_tile_cli.Commands.invoke

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.graph = self.root / "graph.json"
        self.inputs = self.root / "inputs"
        self.inputs.mkdir()
        graph, inputs = example(11, 17, 23, bias=True)
        self.graph.write_bytes(dumps(graph))
        for name, value in inputs.items():
            (self.inputs / f"{name}.bin").write_bytes(value.data)
        self.options = ("--block", 24, "--producer-warps", 1, "--slots", 3,
                        "--acc-registers", 16, "--a-source", "register", "--b-layout", "linear")

    def inspect(self, name, *args):
        return json.loads(self.invoke("wgmma", name, self.graph, *self.options, *args))

    def host(self, name, *args):
        return self.inspect(name, *args, "--inputs", self.inputs)

    def test_instruction_tools(self):
        record = json.loads(self.invoke("wgmma", "decode", "--format", "i8", "--rs", "--acc-registers", 16))
        self.assertEqual(record["word"], "0x0428980b")
        expanded = json.loads(self.invoke("wgmma", "decode", "--word", record["word"], "--expand"))
        self.assertEqual(len(expanded["micro_ops"]), 32)
        self.assertEqual(expanded["left_fprs"], [24, 25, 26, 27])
        self.assertEqual(expanded["micro_ops"][-1]["destinations"][-1]["a_lanes"], [6, 7])
        desc = json.loads(self.invoke("wgmma", "descriptor", "--offset", 128, "--lines", 16, "--pitch", 20))
        self.assertEqual(desc["line_word_addresses"][15][3], 440)
        term = json.loads(self.invoke("wgmma", "descriptor", "--word", desc["word"], "--lines", 16,
                                      "--byte", 442))
        self.assertEqual((term["line"], term["group"], term["byte_in_word"]), (15, 3, 2))
        reduction = json.loads(self.invoke("wgmma", "fedp", "--format", "fp16",
                                           "--left", "3c00", "0", "--right", "4000", "0", "--prior", "3f800000"))
        self.assertEqual(reduction["result"], "0x40400000")
        for args in (("decode", "--word", "0x0428980b", "--rs"), ("decode", "--word", "0408880b"),
                     ("descriptor", "--offset", 0, "--pitch", 8), ("descriptor", "--word", "0", "--pitch", 16)):
            self.invoke("wgmma", *args, expected=1)

    def test_compiler(self):
        report = json.loads(self.invoke("plan", self.graph, "--wgmma", *self.options))
        self.assertEqual(report["backend"], "wgmma")
        self.assertEqual(report["stages"][0]["wgmma_ir"], self.inspect("search"))
        ir = self.invoke("wgmma", "ir", self.graph, *self.options)
        self.assertIn("wgmma_sync f24:f27, x11=%desc_b", ir)
        self.assertIn("%k+2", ir)
        path = self.root / "kernel.cpp"
        self.invoke("emit", self.graph, "--wgmma", *self.options, "-o", path)
        self.assertIn(".insn r 11, 1, 2, x0, x2, x2", path.read_text())
        self.assertFalse(self.inspect("item", "--index", 16)["consumer"])
        self.assertEqual(self.inspect("balance")["spread"]["useful_macs"]["total"], 11*17*23)
        events = self.inspect("events", "--step", 1, "--count", 2)["events"]
        self.assertEqual([e["action"] for e in events], ["wgmma", "cta_fence"]*2)
        refills = self.inspect("refills", "--warp", 1, "--local-origin", 128)["refills"]
        self.assertEqual(refills[0]["descriptor"]["offset_bytes"], 128)
        self.assertTrue(all(r["role"] == "right" for r in refills))

    def test_ownership(self):
        window = self.inspect("window", "--ordinal", 1, "--step", 2)
        self.assertEqual((window["tile"]["width"], window["stripes"][1]["height"]), (1, 3))
        route = self.inspect("route", "--point", "10,16", "--k-start", 18, "--k-count", 1)
        owner, term = route["owner"], route["terms"][0]
        self.assertEqual(owner["tile"], 1)
        self.assertEqual(owner["warp"], 1)
        for operand in ("left", "right"):
            source = self.inspect("source", "--role", operand, "--lane", owner["lane"],
                                  "--ordinal", owner["tile"], "--warp", owner["warp"], "--step", term["step"],
                                  "--micro-op", term["micro_op"], "--word", term["word"])
            del source["micro_op"]
            self.assertEqual(source, term[operand])
        info = self.inspect("local", "--byte", term["right"]["local_byte"])
        self.assertEqual(info["producer"], term["right"]["writer"])
        self.assertEqual(info["consumers"], 2)

    def test_traffic(self):
        report = self.inspect("locality", "--global-only", "--ways", 2)
        self.assertTrue(report["lanes"]["complete"])
        self.assertFalse(report["pack_writes_traced"])
        lines = self.invoke("wgmma", "requests", self.graph, *self.options, "--global-only").splitlines()
        self.assertEqual(len(lines), sum(r["requests"] for r in report["lanes"]["global"]))
        self.assertEqual({json.loads(line)["operand"] for line in lines}, {"a", "b", "bias", "result"})
        self.invoke("wgmma", "requests", self.graph, *self.options, "--request-limit", 1, expected=1)
        self.invoke("wgmma", "refills", self.graph, *self.options, "--local-origin", 3, expected=1)

    def test_host_replay(self):
        whole = self.host("simulate")
        replay = self.host("replay")
        self.assertEqual(whole["output_sha256"]["y"], replay["comparison"]["replay_sha256"])
        self.assertEqual(whole["matrix_instructions"], 12)
        self.assertTrue(replay["comparison"]["exact"])
        self.assertNotIn("device_sha256", replay["comparison"])
        dot = self.host("dot", "--point", "8,0", "--terms")
        self.assertEqual([t["live_terms"] for t in dot["terms"]], [4, 4, 4, 4, 4, 3])
        image = self.host("registers", "--lane", 0, "--warp", 1, "--step", 2)
        self.assertEqual(image["result"]["f0"], [dot["register_word"]])
        self.assertEqual(set(image["descriptors"]), {"x11"})
        self.assertEqual(len(image["a_registers"]), 4)
        for mode, args in (("replay", ("--output-limit", 1)), ("simulate", ("--matrix-limit", 11)),
                           ("dot", ("--point", "8,0", "--matrix-limit", 5)),
                           ("registers", ("--step", 1, "--warp", 1, "--matrix-limit", 3))):
            self.invoke("wgmma", mode, self.graph, *self.options, "--inputs", self.inputs, *args, expected=1)

    def test_variant_axes(self):
        axes = ("--widths", 24, 32, "--acc-counts", 8, 16, "--a-sources", "block", "register",
                "--b-layouts", "linear", "--producer-warps", 2)
        design = json.loads(self.invoke("prune", self.graph, "--wgmma", *axes))
        self.assertEqual(len(design["predictions"]), 8)
        for key, choice in (("--acc-registers", 16), ("--a-source", "linear"), ("--b-layout", "linear")):
            self.invoke("prune", self.graph, "--wgmma", *axes, key, choice, expected=1)
            self.invoke("plan", self.graph, "--wmma", key, choice, expected=1)
        for options in (("--wgmma", "--mx"), ("--wgmma", "--slots", 3, "--fixed-fprs", 7),
                        ("--wgmma", "--a-source", "register", "--acc-registers", 32),
                        ("--wgmma", "--warp-shape", "1x2"), ("--wmma", "--slots", 3)):
            self.invoke("plan", self.graph, *options, expected=1)


if __name__ == "__main__":
    unittest.main()
