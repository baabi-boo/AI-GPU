# SPDX-License-Identifier: Apache-2.0
"""Streaming safetensors export from identity-checked regular files."""

from dataclasses import replace
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_sdk.checkpoint import plan_shards, save_weights
from aigpu_sdk.extent import FileTensor
from aigpu_sdk.safetensors_io import TensorData
from aigpu_sdk.weights import CheckpointError, WeightLimits, open_weights


class Extents(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "data"
        self.file.write_bytes(bytes(range(64)))
        self.target = self.root / "checkpoint"

    def test_blocks(self):
        raw = self.file.read_bytes()
        values = {
            "header": TensorData("U8", (2,), b"ab"),
            "data": FileTensor(self.file, "F32", [3, 5], 4, hashlib.sha256(raw[4:]).hexdigest()),
            "empty": FileTensor(self.file, "U8", (0,), 64),
            "scalar": FileTensor(self.file, "BF16", (), 1),
        }
        limits = WeightLimits(max_read=7)
        shards = plan_shards(values, limits=limits, max_shard_bytes=60)
        receipt = save_weights(self.target, values, max_shard_bytes=60, chunk_bytes=3, limits=limits)
        self.assertEqual(shards, receipt.shards)
        receipt.verify(limits=limits)
        with open_weights(self.target) as store:
            self.assertEqual(store.raw("header"), b"ab")
            self.assertEqual(store.raw("data"), raw[4:])
            self.assertEqual(store.raw("scalar"), raw[1:3])
            self.assertEqual(store.raw("empty"), b"")
        self.assertEqual([len(p) for p in values["data"].chunks(17)], [17, 17, 17, 9])

    def test_invalid_extent(self):
        original = FileTensor(self.file, "U8", (8,))
        for key, value in (("shape", (-1,)), ("shape", (1.,)), ("shape", (True,)),
                           ("offset", 58), ("offset", -1), ("offset", False),
                           ("dtype", "fp32"), ("expected_sha256", "A"*64)):
            with self.assertRaises(CheckpointError):
                replace(original, **{key: value})
        with self.assertRaises(CheckpointError):
            list(original.chunks(0))
        for invalid in (replace(original, dtype="BOOL"),
                        replace(original, expected_sha256="0"*64)):
            with self.assertRaises(CheckpointError):
                save_weights(self.target, {"v": invalid}, chunk_bytes=3)
            self.assertFalse(self.target.exists())

    def test_replaced_after_open(self):
        original = FileTensor(self.file, "I8", (64,))
        stream = original.chunks(20)
        self.assertEqual(next(stream), bytes(range(20)))
        self.file.write_bytes(bytes(64))
        with self.assertRaisesRegex(CheckpointError, "changed"):
            list(stream)
        with self.assertRaisesRegex(CheckpointError, "changed"):
            save_weights(self.target, {"v": original})
        self.assertFalse(self.target.exists())
