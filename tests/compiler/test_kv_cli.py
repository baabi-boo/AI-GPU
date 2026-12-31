# SPDX-License-Identifier: Apache-2.0
"""End-to-end streaming feature archive and compact cache transitions."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import InvalidIR, kv
from aigpu_cc.frontend import write_checkpoint
from aigpu_cc.kv.cli import main
from test_kv_simx import example


class Exchange(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = root = Path(scratch.name)
        self.stream = example()
        self.spec = self.stream.plan.spec
        self.proposal = self.stream.turns[0].chunk
        self.layer = root/"layer.json"
        self.layer.write_bytes(self.spec.dumps())
        self.data = root/"features.safetensors"
        write_checkpoint(self.data, self.proposal.features)
        self.cache = root/"empty"
        receipt = self.call("empty", self.layer, "--position", 11, 2, "-o", self.cache)
        self.pin = receipt["snapshot_sha256"]
        self.features = (self.cache, "--features", self.data, "--active", 3, 2)
        self.decision = (*self.features, "--accept", 1, 2)

    def call(self, *args, fail=False):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = main(list(map(str, args)))
        self.assertEqual(rc, int(fail), err.getvalue())
        if fail:
            self.assertIn("aigpu-kv:", err.getvalue())
            return err.getvalue()
        return json.loads(out.getvalue())

    def test_launch(self):
        graph = self.root/"model.json"
        self.assertEqual(self.call("graph", self.layer, "-o", graph)["graph_sha256"],
                         self.stream.plan.describe()["graph_sha256"])
        self.assertGreater(graph.stat().st_size, 0)
        info = self.call("status", self.cache, "--sha256", self.pin)
        self.assertEqual(info["state_sha256"], self.stream.initial.digest)
        self.call("status", self.cache, "--sha256", "0"*64, fail=True)
        launch = self.call("inputs", *self.decision, "-o", self.root/"inputs.safetensors")
        visit = self.call("trace", *self.decision, "--lane", 0, "--head", 0, "--row", 1)
        self.assertEqual(launch["step"], visit["step"])
        self.call("trace", *self.decision, "--lane", 1, "--head", 0, "--row", 2, fail=True)

    def test_cache_chain(self):
        cache = self.root/"next"
        response = self.call("check", *self.decision, "-o", cache,
                             "--context", self.root/"y.safetensors")
        state = kv.load(cache, expected_sha256=response["snapshot_sha256"])
        self.assertEqual(state, self.stream.verify().steps[0].state)
        fork = self.root/"fork"
        self.call("fork", cache, "--parent", 1, "new", "-o", fork)
        self.assertEqual(kv.load(fork), state.remap((1, None)))
        self.call("rewind", cache, "--remove", 1, 2, "-o", self.root/"before")
        self.assertEqual(kv.load(self.root/"before"), self.stream.initial)
        short = replace(self.spec, chunk=1)
        self.layer.write_bytes(short.dumps())
        self.call("transfer", cache, "--spec", self.layer, "-o", self.root/"short")
        self.assertEqual(kv.load(self.root/"short"), kv.transfer(state, short))
        with self.assertRaises(InvalidIR):
            kv.load(cache, spec=short)
        with self.assertRaises(InvalidIR):
            kv.load(cache, max_bytes=1)
        member = cache/"keys.bin"
        member.write_bytes(member.read_bytes()[:-1])
        with self.assertRaises((InvalidIR, ValueError)):
            kv.load(cache)

    def test_prefill(self):
        dest = self.root/"prefill"
        self.call("prefill", *self.features, "-o", dest, "--context", self.root/"full.safetensors")
        self.assertEqual(kv.load(dest).position, (14, 4))
        self.call("check", *self.features, "--accept", 0, 3, "-o", self.root/"bad", fail=True)
        self.assertFalse((self.root/"bad").exists())
