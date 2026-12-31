# SPDX-License-Identifier: Apache-2.0
"""Exercise the full managed packing, conversion, qualification and input CLI."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import Tensor, dumps
from aigpu_cc.frontend import read_checkpoint, write_checkpoint
from aigpu_cc.lowp.cli import main
from aigpu_cc.lowp.deployment import Deployment
from aigpu_cc.lowp.checkpoint import Archive
from aigpu_sdk.weights import open_weights

from test_lowp_rewrite import projection


class Commands(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        graph, data = projection()
        self.weights = self.root/"source"
        self.runtime = self.root/"runtime"
        self.baseline = self.root/"baseline"
        self.encoded = self.root/"packed"
        self.program = self.root/"program"
        self.graph = self.root/"graph.json"
        self.graph.write_bytes(dumps(graph))
        self.requests = self.document("requests", [
            {"name": "weight", "format": "mxfp4", "search": {"metric": "mae", "radius": 1}},
        ])
        self.recipe = self.document("recipe", {
            "rules": [{"node": "out", "lhs": "mxbf8", "rhs": "mxfp4"}],
            "weights": {"weight": "weight"},
        })
        write_checkpoint(self.baseline, data)
        write_checkpoint(self.weights, {"weight": data.pop("weight")})
        write_checkpoint(self.runtime, data)

    def document(self, name, record):
        path = self.root/f"{name}.json"
        path.write_text(json.dumps(record))
        return path

    def call(self, *argv, status=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = main([str(a) for a in argv])
        self.assertEqual(result, status, f"{argv} -> {err.getvalue()}")
        if status == 1:
            self.assertIn("aigpu-lowp:", err.getvalue())
            return err.getvalue()
        self.assertFalse(err.getvalue())
        return json.loads(out.getvalue())

    def convert(self):
        return self.call("convert", self.weights, self.requests, "-o", self.encoded)

    def deploy(self):
        sha = self.convert()["catalog_sha256"]
        result = self.call("rewrite", self.graph, self.recipe, "--packed", self.encoded,
                           "--catalog-sha256", sha, "-o", self.program)
        return result["deployment_sha256"]

    def test_conversion(self):
        self.assertEqual(len(self.call("formats")), 6)
        plan = self.call("plan", self.weights, self.requests, "--chunk-bytes", 80)
        self.assertEqual(plan["matrices"][0]["rows_per_chunk"], 1)
        receipt = self.convert()
        sha = receipt["catalog_sha256"]
        table = self.call("inspect", self.encoded, "--sha256", sha)
        self.assertEqual(table["bytes"], plan["output_bytes"])
        self.assertFalse(self.call("verify", self.encoded)["source_recomputed"])
        checked = self.call("verify", self.encoded, "--source", self.weights, "--sha256", sha)
        self.assertEqual(checked["verified_bytes"], plan["output_bytes"])
        self.assertTrue(checked["source_recomputed"])
        self.call("verify", self.encoded, "--max-work", 500, status=1)
        self.call("quality", self.encoded, "weight", "--read-bytes", 8, status=1)
        distribution = self.call("quality", self.encoded, "weight")
        quality = self.call("quality", self.encoded, "weight", "--source", self.weights)
        self.assertEqual(quality["distribution"], distribution)
        self.assertAlmostEqual(quality["mae"], receipt["calibration"]["weight"]["loss"])
        item = self.call("sample", self.encoded, "weight", 1, 3)
        self.assertEqual(item["location"]["bit"], 4)
        target = self.root/"plain"
        self.call("unpack", self.encoded, "-o", target)
        with open_weights(target) as plain:
            value = plain.raw("weight")
            self.assertEqual(len(value), 700)
        self.call("sample", self.encoded, "weight", 6, 2, status=1)
        self.call("sample", self.encoded, "missing", 1, 2, status=1)
        self.call("inspect", self.encoded, "--sha256", "0"*64, status=1)

    def test_allocate(self):
        jobs = self.document("jobs", [{"name": "weight", "formats": ["mxfp4", "mxfp8"]}])
        request = self.root/"generated.json"
        base = ("balance", self.weights, jobs, "--metric", "mae", "--radius", 2)
        result = self.call(*base, "--capacity", 100, "-o", request)
        self.assertEqual(result["selected"]["packed_bytes"], 100)
        sha = result["selected"]["catalog_sha256"]
        self.call("convert", self.weights, request, "--expected-catalog", sha, "-o", self.encoded)
        other = self.call(*base, "--capacity", 1000, "--convert", self.root/"better")
        self.assertGreater(other["converted"]["packed_bytes"], 100)
        self.call(*base, "--capacity", 99, status=1)
        self.call(*base, "--capacity", 101, "--transitions", 1, status=1)
        invalid = self.document("bad", [{"format": "mxfp4", "missing": 1}])
        self.call("plan", self.weights, invalid, status=1)
        self.call("balance", self.weights, invalid, "--capacity", 100, status=1)

    def test_runtime(self):
        digest = self.deploy()
        base = (self.program, "--packed", self.encoded, "--sha256", digest)
        result = self.call("verify-rewrite", *base)
        self.assertEqual(result["deployment_sha256"], digest)
        self.assertEqual(len(result["change"]["external"]), 2)
        assessed = self.call("assess", *base, "--inputs", self.baseline, "--taps", "--max-abs", 0, status=3)
        self.assertFalse(assessed["accepted"])
        self.assertEqual(assessed["additional_taps"][0]["name"], "out")
        self.call("assess", *base, "--inputs", self.baseline, "--min-cosine", 0.)
        self.call("assess", *base, status=1)
        invocation = self.root/"invocation"
        self.call("inputs", *base, "--inputs", self.baseline, "-o", invocation, status=1)
        self.assertFalse(invocation.exists())
        self.call("inputs", *base, "--inputs", self.runtime, "-o", invocation)
        with Archive(self.encoded) as archive:
            restored = Deployment.read(self.program, archive=archive)
            self.assertEqual(read_checkpoint(restored.graph, invocation),
                             restored.read_inputs(self.runtime, archive=archive))
        self.call("verify-rewrite", self.program, "--chunk-bytes", 1024, status=1)

    def test_unused_options(self):
        graph, inputs = projection()
        path = self.root/"constant.json"
        path.write_bytes(dumps(graph.specialize(inputs)))
        spec = self.document("fixed", {"rules": [{"node": "out", "lhs": "mxfp4", "rhs": "mxfp4"}]})
        self.call("rewrite", path, spec, "-o", self.program)
        with self.subTest(command="assess"):
            self.call("assess", self.program, "--read-bytes", 0, status=1)
        with self.subTest(command="compare"):
            self.call("compare", "--variant", f"fixed={self.program}", "--batch", "example",
                      "--chunk-bytes", 0, status=1)

    def test_validation(self):
        self.deploy()
        gates = self.document("gates", {
            "numeric": {"max_relative_l2": 1.},
            "classification": {"output": "score", "top_k": 2, "max_accuracy_drop": 1.},
        })
        labels = self.root/"labels"
        write_checkpoint(labels, {"labels": Tensor.from_array([[1, 2, 3], [0, -100, 1]], dtype="i32")})
        suite = ("--batch", f"tiny={self.baseline}", "--labels", f"tiny={labels}", "--gates", gates)
        target = self.root/"evidence.json"
        trial = ("qualify", self.program, "--packed", self.encoded, *suite)
        result = self.call(*trial, "-o", target)
        self.assertEqual(result["batches"][0]["classification"]["rows"], 5)
        sha = result["evidence_sha256"]
        self.call(*trial, "--check", target, "--evidence-sha256", sha)
        self.call(*trial, "--evidence-sha256", sha, status=1)
        self.call(*trial, "--batch", f"tiny={self.baseline}", status=1)
        self.call(*trial, "--max-classes", 4, status=1)
        second = self.root/"other"
        spec = self.document("other", {"rules": [{"node": "out", "lhs": "mxfp4", "rhs": "mxfp4"}]})
        self.call("rewrite", self.graph, spec, "-o", second)
        sweep = ("compare", *suite, "--variant", f"external={self.program}", "--weights", f"external={self.encoded}",
                 "--variant", f"dynamic={second}")
        report = self.call(*sweep, "--criterion", "size", "-o", self.root/"selected.json")
        self.assertEqual(len(report["trials"]), 2)
        self.assertEqual(report["selection"]["name"], "dynamic")
        self.assertIsNone(self.call(*sweep, "--capacity", 1, status=3)["selection"])
        self.call(*sweep, "--weights", f"extra={self.encoded}", status=1)
