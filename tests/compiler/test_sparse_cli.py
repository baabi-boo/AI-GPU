# SPDX-License-Identifier: Apache-2.0
"""Exercise sparse code generation, register inspection and projection deployment."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import dumps, loads, sparse
from aigpu_cc.rv64.cli import main
from aigpu_cc.rv64x.matrix import MatrixType
from test_sparse import example
from test_sparse_convert import trainable
import test_tile_cli


class SparseCommands(unittest.TestCase):
    invoke = test_tile_cli.Commands.invoke

    def files(self, suffix, tensor_map):
        directory = self.root / suffix
        directory.mkdir()
        for name, tensor in tensor_map.items():
            (directory / (name+".bin")).write_bytes(tensor.data)
        return directory

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.graph = self.root / "network.json"
        g, inputs = example(m=5, n=7, k=17, dtype="fp16", bias=False)
        self.graph.write_bytes(dumps(g))
        self.inputs = self.files("inputs", inputs)
        self.opts = ("--warp-shape", "1x1", "--producer-warps", 1, "--staging", "both", "--slots", 2)

    def cmd(self, action, *args, feed=False, expected=0):
        options = ("--inputs", self.inputs) if feed else ()
        return self.invoke("sparse", action, self.graph, *self.opts, *options, *args, expected=expected)

    def test_disassembly(self):
        for fmt in MatrixType:
            op = sparse.Instruction(fmt)
            words = [hex(sparse.Load(op, 9).word), hex(op.word)]
            info = json.loads(self.invoke("sparse", "decode", "--words", *words, "--expand"))
            self.assertEqual(int(info["word"], 16), op.word)
            self.assertEqual(info["load"]["input"], fmt.value)
            self.assertEqual(len(info["operations"]), 16)
            native = json.loads(self.invoke("sparse", "decode", "--format", fmt.value))
            self.assertEqual(native, op.describe())
        broken = self.invoke("sparse", "decode", "--words", "1234", expected=1)
        self.assertIn("sparse", broken)
        mixed = [hex(sparse.Load(op, 2).word), hex(sparse.Instruction(MatrixType.I8).word)]
        self.assertIn("disagree", self.invoke("sparse", "decode", "--words", *mixed, expected=1))

    def test_plan_and_trace(self):
        backend = json.loads(self.invoke("plan", self.graph, "--sparse", *self.opts))
        self.assertEqual(backend["backend"], "sparse")
        self.assertIn("tcu_ld.sp", self.cmd("ir"))
        plan = json.loads(self.cmd("search"))
        chosen = plan["selected"]
        self.assertEqual(chosen, plan["isolated_candidates"][0])
        self.assertEqual(chosen, backend["stages"][0]["sparse_ir"])
        slots = json.loads(self.cmd("local", "--byte", 0))
        self.assertEqual(slots["region"], "selectors")
        word = json.loads(self.cmd("selector", "--word", 0, "--step", 1))
        self.assertEqual(word["copy"]["thread"], 8)
        loc = json.loads(self.cmd("locality", "--sets", 2, "--ways", 2))
        self.assertEqual(loc["read_bytes"], chosen["cost"]["global_bytes"]-chosen["cost"]["stores"])
        requests = list(map(json.loads, self.cmd("requests", "--global-only").splitlines()))
        self.assertTrue(any(item["operand"] == "mask" for item in requests))
        failure = self.cmd("requests", "--request-limit", 5, expected=1)
        self.assertIn("requests", failure)
        self.assertIn("select one", self.invoke("plan", self.graph, "--wmma", "--sparse", expected=1))
        self.assertIn("sparse", self.cmd("search", "--node", "absent", expected=1))

    def test_prune(self):
        info = json.loads(self.invoke("prune", self.graph, "--sparse", "--widths", 16, 24,
                                      "--staging-modes", "right", "both", "--producer-counts", 1))
        self.assertEqual(len(info["predictions"]), 4)
        self.assertEqual(len(info["design"]["variants"]), 4)

    def test_trace_and_arithmetic(self):
        route = json.loads(self.cmd("route", "--point", "4,6", "--k", 16, feed=True))
        self.assertTrue(route["selected"])
        self.assertEqual(route["step"], 1)
        target = json.loads(self.cmd("destination", "--point", "4,6"))
        self.assertEqual(route["output_byte"], target["destination"]["byte"])
        item = json.loads(self.cmd("item", "--index", target["task"]["item"]))
        self.assertEqual(item, target["task"])
        replay = json.loads(self.cmd("simulate", feed=True))
        self.assertEqual(replay["matrix_instructions"], 2)
        failure = self.cmd("simulate", "--matrix-limit", 1, feed=True, expected=1)
        self.assertIn("WMMA", failure)
        with self.subTest("invalid point"):
            self.assertIn("coordinates", self.cmd("destination", "--point", "4", expected=1))
        details = json.loads(self.cmd("value", "--row", 4, "--column", 6, "--step", 1, feed=True))
        self.assertEqual(details["steps"][0]["lane"], item["lane"])
        self.assertEqual(len(details["steps"]), 2)
        record = self.cmd("capture", "--step", 1, feed=True)
        issue = self.root / "issue.json"
        issue.write_text(record)
        observed = self.root / "observed.json"
        observed.write_text(self.cmd("capture", "--step", 1, "--part", "output", feed=True))
        self.assertEqual(json.loads(self.invoke("sparse", "execute", issue)), json.loads(observed.read_bytes()))
        report = json.loads(self.invoke("sparse", "execute", issue, "--observed", observed))
        self.assertTrue(report["equal"])
        packet = self.root / "packet"
        packet.write_bytes(sparse.Issue.parse(json.loads(record)).load.bytes())
        unpacked = json.loads(self.invoke("sparse", "packet", packet, "--format", "fp16"))
        self.assertEqual(unpacked, details["packet"])
        bad = json.loads(observed.read_bytes())
        bad["f2"][4] ^= 1
        observed.write_text(json.dumps(bad))
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            status = main(["sparse", "execute", str(issue), "--observed", str(observed)])
        self.assertEqual(status, 1)
        self.assertIn("mismatch", err.getvalue())
        self.assertEqual(json.loads(out.getvalue())["details"][0]["lane"], 4)

    def test_conversion(self):
        projection, feeds = trainable(sparse_weights=True)
        self.graph.write_bytes(dumps(projection.graph))
        self.inputs = self.files("vectors", feeds[0])
        spec = json.loads(self.invoke("sparse", "projection", self.graph))
        self.assertEqual(spec["weight"], "w")
        report = json.loads(self.invoke("sparse", "convert", self.graph))
        self.assertEqual(report["constant_bytes_saved"], 8)
        body = self.invoke("sparse", "convert", self.graph, "--graph-only")
        self.assertEqual(loads(body.encode()), projection.compress().graph)
        passed = json.loads(self.cmd("assess", "--require-saving", feed=True))
        self.assertTrue(passed["passed"])

    def test_fit_and_verify(self):
        projection, feeds = trainable()
        self.graph.write_bytes(dumps(projection.graph))
        self.inputs = self.files("vectors", feeds[0])
        held = self.files("holdout", feeds[1])
        args = ("--validation", held, "--require-saving", "--refit")
        report = json.loads(self.cmd("fit", *args, feed=True))
        self.assertEqual(report["conversion"]["calibration"]["refitted_groups"], 2)
        digest = report["assessment_sha256"]
        chosen = self.cmd("fit", *args, "--graph-only", "--sha256", digest, feed=True)
        self.assertEqual(loads(chosen.encode()).nodes[-1].kind, "dot_sparse")
        rejected = self.cmd("fit", *args, "--sha256", "1"*64, feed=True, expected=1)
        self.assertIn("digest", rejected)
        rejected = self.cmd("fit", *args, "--vector-limit", 1, feed=True, expected=1)
        self.assertIn("budget", rejected)
        self.assertIn("occupied", self.invoke("sparse", "convert", self.graph, expected=1))
        self.assertIn("failed", self.cmd("fit", "--graph-only", feed=True, expected=1))
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()):
            status = main(["sparse", "fit", str(self.graph), "--inputs", str(self.inputs)])
        self.assertEqual(status, 1)
        self.assertFalse(json.loads(out.getvalue())["passed"])
