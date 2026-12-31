# SPDX-License-Identifier: Apache-2.0
"""Exercise scaled diagnostics from a standalone TensorIR graph and byte bindings."""

import json
from pathlib import Path
import tempfile
import unittest

from aigpu_cc import mx
from aigpu_cc.ir import dumps
from aigpu_cc.rv64x import Role
import test_tile_cli
from test_mx import example
from test_mx_replay import chained


class ScaledCommands(unittest.TestCase):
    invoke = test_tile_cli.Commands.invoke

    def setUp(self):
        job = tempfile.TemporaryDirectory()
        self.addCleanup(job.cleanup)
        self.root = Path(job.name)
        self.graph = self.root / "packed.json"
        self.inputs = self.root / "inputs"
        self.setup_inputs(*example("mxfp4", 3, 9, 67))
        self.source = ("--producer-warps", "1", "--warp-shape", "1x2", "--staging", "both", "--slots", 2)

    def setup_inputs(self, graph, inputs):
        self.graph.write_bytes(dumps(graph))
        self.inputs.mkdir()
        for name, data in inputs.items():
            (self.inputs / f"{name}.bin").write_bytes(data.data)

    def inspect(self, mode, *args):
        return json.loads(self.invoke("mx", mode, self.graph, *self.source, *args))

    def host(self, mode, *args):
        return self.inspect(mode, "--inputs", self.inputs, *args)

    def test_instructions(self):
        matrix = mx.Instruction("nvfp4")
        sequence = mx.Sequence(matrix, mx.Load(matrix, Role.A, 14), mx.Load(matrix, Role.B, 10))
        expected = [hex(word) for word in sequence.words]
        report = json.loads(self.invoke("mx", "decode", "--words", *expected, "--expand"))
        self.assertEqual(report["matrix"]["input"], "nvfp4")
        self.assertEqual(report["left"]["address"], "x14")
        self.assertEqual(len(report["micro_ops"][0]["sources"]), 8)
        report = json.loads(self.invoke("mx", "decode", "--format", "mxfp8"))
        self.assertEqual(report["shape"], [8, 8, 32])
        report = json.loads(self.invoke("mx", "fedp", "--format", "mxfp4", "--left", "22", "0",
                                        "--right", "22", "0", "--scales", "7f", "7f", "--prior", "3f800000"))
        self.assertEqual(report["reduction"]["rounding"]["value"], 3)
        for words in (["-0"], ["3ffffffff"], ["x"], expected[::-1], expected[:2]):
            self.invoke("mx", "decode", "--words", *words, expected=1)

    def test_ir_and_search(self):
        summary = json.loads(self.invoke("plan", self.graph, "--mx", *self.source))
        self.assertEqual(summary["backend"], "mx")
        self.assertEqual(summary["stages"][0]["block"], 24)
        self.assertEqual(summary["stages"][0]["mx_ir"]["cost"], self.inspect("search")["cost"])
        ir = self.invoke("mx", "ir", self.graph, *self.source)
        self.assertIn("pack.scale", ir)
        self.assertIn("tcu_ld.mx", ir)
        self.assertIn("wmma_sync.mxfp4", ir)
        source = self.root / "generated.cpp"
        self.invoke("emit", self.graph, "--mx", *self.source, "-o", source)
        self.assertIn(".insn r 11, 0, 2, x0, x10", source.read_text())
        design = json.loads(self.invoke("prune", self.graph, "--mx", "--widths", 16, 24,
                                        "--staging", "left", "--producer-warps", 1))
        self.assertEqual(len(design["predictions"]), 2)
        self.assertTrue(all(choice["mx"] for choice in design["design"]["variants"]))
        self.assertFalse(self.inspect("item", "--index", 16)["consumer"])
        self.assertEqual(self.inspect("balance")["distribution"]["useful_products"]["total"], 3*9*67)
        self.assertEqual(len(self.inspect("events", "--step", 1)["events"]), 2)

    def test_address_routes(self):
        tile = self.inspect("window", "--step", 1)
        self.assertEqual(tile["active_k"], 3)
        self.assertEqual(len(tile["consumers"]), 2)
        route = self.inspect("route", "--point", "2,8", "--k", 66)
        warp = route["owner"]["warp"]
        self.assertEqual(warp, 1)
        for role in ("left", "right"):
            entry = route[role]
            writer = entry["data_writer"]
            own = self.inspect("local", "--byte", writer["offset"], "--step", 1)
            self.assertEqual(own, self.inspect("pack", "--word", writer["ordinal"], "--role", role, "--step", 1))
            source = self.inspect("source", "--role", role, "--step", 1, "--lane", entry["lane"],
                                  "--fpr", entry["register"], "--warp", warp)
            self.assertEqual(source, own)
            self.assertIn(entry["data_byte"], own["bytes"])
            self.assertEqual(entry["scale_byte"], own["scale_byte"])

    def test_global_traffic(self):
        report = self.inspect("locality", "--global-only", "--ways", 2, "--sets", 8, "--write-allocate")
        self.assertTrue(report["complete"])
        self.assertFalse(report["local"])
        self.assertTrue(report["cache_model"]["write_allocate"])
        lines = self.invoke("mx", "requests", self.graph, *self.source, "--global-only").splitlines()
        records = [json.loads(line) for line in lines]
        self.assertEqual(len(records), sum(item["requests"] for item in report["global"]))
        self.assertEqual({item["operand"] for item in records},
                         {"scale_a", "scale_b", "a", "b", "validate_a", "validate_b", "result"})

    def test_host_diagnostics(self):
        simulation = self.host("simulate")
        self.assertEqual(simulation["matrix_instructions"], 4)
        self.assertEqual(simulation["mx_elements"], 27)
        record = self.host("replay")
        self.assertTrue(record["comparison"]["exact"])
        self.assertEqual(record["comparison"]["replay_sha256"], simulation["output_sha256"]["out"])
        self.assertNotIn("device_sha256", record["comparison"])
        images = self.host("registers", "--lane", 0)
        self.assertEqual(len(images["left"]["metadata"]), 64)
        self.assertEqual(len(images["right"]["values"]), 1)
        dot = self.host("dot", "--point", "1,8", "--terms")
        self.assertEqual(dot["terms"], 67)
        self.assertEqual(dot["tfr_fp32"], dot["scalar_fp32"])
        self.assertEqual(dot["boundaries"][-1]["step"], 1)
        self.inputs = self.root / "dynamic"
        self.setup_inputs(*chained())
        self.assertEqual(self.host("dot", "--point", "0,1,1", "--node", "last")["producer_matrices"], 2)
        self.invoke("mx", "replay", self.graph, *self.source, "--inputs", self.inputs,
                    "--node", "last", "--matrix-limit", 3, expected=1)
        self.assertIn("--node", self.invoke("mx", "search", self.graph, expected=1))

    def test_malformed_descriptors(self):
        report = self.host("preflight", "--matrix-limit", 1)
        self.assertTrue(report["valid_inputs"])
        packet = self.inputs / "out_sa.bin"
        packet.write_bytes(bytes([255]) + packet.read_bytes()[1:])
        report = self.host("preflight", "--matrix-limit", 1)
        self.assertFalse(report["valid_inputs"])
        fault, = report["left"]["defects"]
        self.assertEqual(fault["first"]["coordinates"], [0, 0])
        self.assertEqual(fault["first"]["scale"], 255)
        message = self.invoke("mx", "preflight", self.graph, *self.source, "--inputs", self.inputs,
                              "--require-valid", expected=1)
        self.assertIn("reserved scale", message)

    def test_rejections(self):
        for mode in (["--shared"], ["--wmma"], ["--tile", "1x1x1x1x1"]):
            self.invoke("plan", self.graph, "--mx", *mode, expected=1)
        for command, args in (
            ("requests", ["--request-limit", 1]), ("window", ["--step", 2]),
            ("route", ["--point", "1", "--k", 8]), ("route", ["--point", "٣,٧", "--k", 8]),
            ("local", ["--byte", -1]), ("source", ["--role", "left", "--fpr", 24, "--lane", 0]),
            ("events", ["--count", 1025]), ("pack", ["--word", -1, "--role", "right"]),
            ("simulate", ["--inputs", self.inputs, "--arena-limit", 2]),
            ("registers", ["--inputs", self.inputs, "--matrix-limit", 1, "--warp", 1]),
        ):
            self.invoke("mx", command, self.graph, *self.source, *args, expected=1)
