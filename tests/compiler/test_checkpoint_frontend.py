# SPDX-License-Identifier: Apache-2.0
"""Checkpoint imports, binding transforms, CLI execution and verified output export."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, TensorType, dumps
from aigpu_cc.cli import main
from aigpu_cc.frontend import (
    WeightBinding, bind_weights, load_bindings, plan_bindings, read_checkpoint,
    tensor_data, write_checkpoint,
)
from aigpu_cc.program import Options
from aigpu_sdk.safetensors_io import write_safetensors
from aigpu_sdk.weights import open_weights


class CheckpointFrontend(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / "weights.safetensors"
        self.weights = np.arange(-12, 12, dtype="i1").reshape((8, 3))
        write_safetensors(self.file, {
            "embed.weight": ("I8", self.weights.shape, self.weights.tobytes()),
            "embed.scale": ("F16", (3,), bytes(6)),
        })
        b = Builder()
        x = b.input("x", (2, 3), "i8")
        w = b.input("weight", (3, 4), "i8", "column")
        product = b.op("matmul", x, w, name="product")
        self.graph = b.finish(product)

    def test_select_transpose_and_pin(self):
        raw = self.weights[2:6].tobytes()
        sha = hashlib.sha256(raw).hexdigest()
        binding = {"weight": WeightBinding("embed.weight", (2, 6), (1, 0), sha)}
        with open_weights(self.file) as store:
            read, = plan_bindings(self.graph, store, binding)
            self.assertFalse(read.rearrange)
            self.assertEqual(read.storage_axes, (0, 1))
        specialized = bind_weights(self.graph, self.file, binding)
        self.assertEqual(tuple(i.name for i in specialized.inputs), ("x",))
        self.assertEqual(specialized.constants[0].value.data, raw)
        np.testing.assert_array_equal(specialized.constants[0].value.array(), self.weights[2:6].T)
        bad = {"weight": WeightBinding("embed.weight", (2, 6), (1, 0), "0" * 64)}
        with self.assertRaisesRegex(InvalidIR, "digest mismatch"):
            bind_weights(self.graph, self.file, bad)

    def test_header_only_rejections(self):
        invalid = [
            {"x": WeightBinding("embed.weight", (0, 2)), "weight": "missing"},
            {"weight": "embed.weight"},
            {"weight": WeightBinding("embed.weight", (0, 4), (0, 0))},
            {"x": "embed.scale"},
            {"bad": "embed.weight"},
        ]
        with open_weights(self.file) as store, patch.object(store, "raw", side_effect=AssertionError):
            for binding in invalid:
                with self.assertRaises(InvalidIR):
                    load_bindings(self.graph, store, binding)
            with self.assertRaisesRegex(InvalidIR, "exceed"):
                load_bindings(self.graph, store, {"x": WeightBinding("embed.weight", (0, 2))}, max_bytes=5)
            with self.assertRaisesRegex(InvalidIR, "unexpected checkpoint"):
                load_bindings(self.graph, store, {}, exact=True)
        for attrs in ({"rows": (1, 1)}, {"axes": [1, 0]}, {"sha256": "invalid"}):
            with self.assertRaises(InvalidIR):
                WeightBinding("x", **attrs)
        with self.assertRaises(InvalidIR):
            bind_weights(self.graph, self.file, {})
        with self.assertRaises(InvalidIR):
            Options("dxa", host_ops=("reulu",))

    def test_round_trip_all_dtypes(self):
        b = Builder()
        values = {}
        for dtype, count in (("i8", 1), ("u8", 1), ("i32", 4), ("bool", 1),
                             ("fp16", 2), ("bf16", 2), ("fp32", 4)):
            spec = TensorType((2, 3, 4), dtype, "column")
            raw = bytes(range(count * 24))
            if dtype == "bf16":
                raw = b"\x81\x7f" + raw[2:]
            if dtype == "bool":
                raw = bytes(i % 2 for i in range(24))
            values[b.input(f"value_{dtype}", spec)] = Tensor(spec, raw)
        graph = b.finish(*values)
        receipt = write_checkpoint(self.root / "roundtrip", values, max_shard_bytes=96)
        receipt.verify()
        self.assertEqual(values, read_checkpoint(graph, receipt.path))
        self.assertEqual(tensor_data(values["value_bf16"]).data[:2], b"\x81\x7f")
        with self.assertRaises(InvalidIR):
            read_checkpoint(graph.slice(("value_bool",)), receipt.path)

    def cli(self, *args, status=0):
        out = StringIO()
        err = StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = main([str(v) for v in args])
        self.assertEqual(result, status, err.getvalue())
        return json.loads(out.getvalue()) if status == 0 else err.getvalue()

    def test_cli(self):
        inventory = self.cli("weights", self.file, "--prefix", "embed.w", "--digests")
        self.assertEqual(set(inventory["tensors"]), {"embed.weight"})
        self.assertEqual(inventory["tensors"]["embed.weight"]["sha256"],
                         hashlib.sha256(self.weights.tobytes()).hexdigest())
        b = Builder()
        x = b.input("x", (2, 3), "i8")
        w = b.input("w", self.weights.shape, "i8", "column")
        y = b.op("matmul", x, w, transpose_b=True, name="scores")
        mask = b.op("gt", y, b.op("fill", shape=(), dtype="i32", value=0), name="mask")
        graph = self.root / "graph.json"
        graph.write_bytes(dumps(b.finish(y, mask)))
        bundle, output, dest = self.root / "program", self.root / "run", self.root / "result"
        compile_args = ("compile", graph, "--weights", self.file, "--target", "reference", "-o", bundle)
        self.assertIn("--bind", self.cli(*compile_args, status=1))
        self.assertIn("duplicate", self.cli(*compile_args, "--bind", "w", "--bind", "w", status=1))
        result = self.cli(*compile_args, "--bind", "w=embed.weight")
        self.assertEqual(list(result["inputs"]), ["x"])
        a = np.arange(6, dtype="i1").reshape(2, 3)
        checkpoint = write_checkpoint(self.root / "inputs", {"x": Tensor.from_array(a)})
        args = (bundle, "--checkpoint", checkpoint.path)
        self.cli("run", *args, "-o", output)
        verification = self.cli("verify", *args, "--run", output)
        exported = self.cli("export", *args, "--run", output, "-o", dest, "--shard-bytes", "64")
        self.assertEqual(exported["verified"], verification)
        self.assertEqual(len(exported["shards"]), 2)
        with open_weights(dest) as store:
            expected = a.astype("i4") @ self.weights.T
            np.testing.assert_array_equal(store.array("scores"), expected)
            np.testing.assert_array_equal(store.array("mask"), expected > 0)
            self.assertEqual(store.metadata["bundle_sha256"], result["bundle_sha256"])
        (output / "outputs" / "scores.bin").write_bytes(bytes(64))
        target = self.root / "invalid"
        self.assertIn("recomputed graph", self.cli("export", *args, "--run", output,
                                                  "-o", target, status=1))
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
