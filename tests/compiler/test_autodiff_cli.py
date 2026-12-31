# SPDX-License-Identifier: Apache-2.0
"""Round-trip generated graphs and their safetensors argument bindings."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import autodiff as ad, dumps, fingerprint, load
from aigpu_cc.autodiff.cli import main
from aigpu_cc.frontend import read_checkpoint
from test_autodiff import example


class Commands(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name)
        self.graph, self.values = example()
        self.source = self.folder / "source.json"
        self.source.write_bytes(dumps(self.graph))
        self.feed = self.folder / "feed"
        self.feed.mkdir()
        for key, tensor in self.values.items():
            (self.feed / f"{key}.bin").write_bytes(tensor.data)

    def call(self, action, *options, mode="grad", status=0):
        output, error = StringIO(), StringIO()
        args = (action, self.source, "--mode", mode, "--wrt", "x", "--wrt", "w",
                "--root", "loss", *options)
        with redirect_stderr(error), redirect_stdout(output):
            result = main(list(map(str, args)))
        self.assertEqual(result, status, error.getvalue())
        if status == 1:
            self.assertIn("aigpu-ad:", error.getvalue())
            return error.getvalue()
        return json.loads(output.getvalue())

    def test_emit(self):
        for mode in ("vjp", "grad", "jvp", "hvp", "ones"):
            generated = self.folder / f"{mode}.json"
            plan = self.call("plan", mode=mode)
            result = self.call("emit", "-o", generated, mode=mode)
            self.assertEqual(plan, result)
            graph = load(generated)
            digest = fingerprint(graph)
            check = self.call("verify", "--candidate", generated, "--sha256", digest, mode=mode)
            self.assertEqual(check["graph"]["sha256"], digest)
            output = self.folder / f"args-{mode}"
            extra = ("--random-seed", 23) if mode in ("vjp", "jvp", "hvp") else ()
            stage = self.call("stage", "--inputs", self.feed, *extra, "-o", output, mode=mode)
            self.assertEqual(stage["graph_sha256"], digest)
            self.assertEqual(set(read_checkpoint(graph, output)), {key.name for key in graph.inputs})
            self.call("emit", "-o", generated, mode=mode, status=1)
        self.call("verify", "--candidate", self.source, status=1)
        self.call("verify", "--candidate", self.folder / "grad.json", "--sha256", "0"*64, status=1)

    def test_phases(self):
        plan = self.call("plan", "--phase", "forward", "--saved-bytes", 8)
        other = self.call("plan", "--phase", "backward", "--save", "squared")
        self.assertEqual(plan["split"]["saved"], ["squared"])
        self.assertEqual(other["split"]["forward_sha256"], plan["graph"]["sha256"])
        self.assertEqual(other["graph"]["sha256"], plan["split"]["backward_sha256"])
        self.call("plan", "--phase", "backward", mode="jvp", status=1)
        self.call("plan", "--save", "squared", status=1)
        self.call("plan", "--max-uses", 1, status=1)

    def test_check_and_matrix(self):
        probe = self.call("check", "--inputs", self.feed, mode="vjp")
        self.assertEqual([v["method"] for v in probe["checks"]], ["finite_difference", "pairing"])
        self.assertTrue(all(v["passed"] for v in probe["checks"]))
        self.call("check", "--inputs", self.feed, "--step", 1., status=3)
        matrix = self.folder / "H.bin"
        record = self.call("matrix", "--inputs", self.feed, "-o", matrix)
        self.assertEqual(record["matrix"]["trace"], 16.)
        np.testing.assert_array_equal(np.fromfile(matrix, "<f4"), [8., 0., 4., 0., 8., 6., 4., 6., 0.])
        self.call("matrix", "--inputs", self.feed, "--strategy", "rows", status=1)
        other = self.call("matrix", "--inputs", self.feed, "--strategy", "rows", mode="vjp")
        self.assertEqual(other["matrix"]["evaluations"], 1)
        self.call("check", "--inputs", self.feed, "--probe-elements", 1, status=1)

    def test_explicit_directions(self):
        pb = ad.vjp(self.graph, ("x", "w"), "loss")
        seed = ad.directions(pb.seed_types)
        (self.feed / "loss.bin").write_bytes(seed["loss"].data)
        output = self.folder / "prepared"
        options = ("stage", "--inputs", self.feed, "--vectors", self.feed, "-o", output)
        self.call(*options, mode="vjp")
        self.assertEqual(read_checkpoint(pb.graph, output), pb.feed(self.values, seed))
        self.call(*options, status=1)
        self.call(*options, "--arena-limit", 12, mode="vjp", status=1)
        self.call("stage", "--inputs", self.feed, "-o", output, mode="vjp", status=1)
