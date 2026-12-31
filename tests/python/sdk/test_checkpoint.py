# SPDX-License-Identifier: Apache-2.0
import hashlib
from pathlib import Path
import tempfile
import unittest

from aigpu_sdk.checkpoint import plan_shards, save_weights
from aigpu_sdk.safetensors_io import TensorData, serialize_safetensors
from aigpu_sdk.weights import CheckpointError, WeightLimits, open_weights


class Export(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "model"
        self.data = {
            "layer2.weight": TensorData("F16", (3, 2), bytes(range(12))),
            "layer1.weight": TensorData("I8", (2, 3), bytes(range(6))),
            "layer2.bias": TensorData("BF16", (3,), bytes(range(6, 12))),
            "empty": TensorData("U8", (0,), b""),
            "温度": TensorData("F32", (), b"\0\0\x80?"),
        }

    def test_single_file_matches_existing_writer(self):
        meta = {"format": "pt"}
        receipt = save_weights(self.out, self.data, metadata=meta, chunk_bytes=1)
        receipt.verify()
        self.assertEqual(receipt.path, self.out)
        self.assertEqual(len(receipt.shards), 1)
        actual = (self.out / "model.safetensors").read_bytes()
        self.assertEqual(actual, serialize_safetensors(self.data, metadata=meta))
        self.assertEqual(dict(receipt.digests), {name: hashlib.sha256(t.data).hexdigest()
                                                 for name, t in self.data.items()})
        with self.assertRaises(FileExistsError):
            save_weights(self.out, self.data)
        receipt.verify()

    def test_reshard_and_select(self):
        meta = {"source": "test"}
        receipt = save_weights(self.out, self.data, metadata=meta, max_shard_bytes=12)
        receipt.verify()
        self.assertEqual([shard.nbytes for shard in receipt.shards], [12, 12, 4])
        self.assertEqual(receipt.shards[0].filename, "model-00001-of-00003.safetensors")
        with open_weights(self.out, limits=WeightLimits(max_read=2)) as weights:
            self.assertEqual(weights.index_metadata, {"total_size": 28})
            selected = save_weights(self.root / "selected", weights,
                                    names={"x": "layer2.weight", "y": "layer2.weight", "z": "温度"},
                                    max_shard_bytes=24)
        selected.verify()
        with open_weights(selected.path) as copied:
            self.assertEqual(copied.metadata, meta)
            self.assertEqual(copied.keys(), ("x", "y", "z"))
            self.assertEqual(copied.raw("x"), self.data["layer2.weight"].data)
            self.assertEqual(copied.raw("x"), copied.raw("y"))
            self.assertEqual(copied.array("z").item(), 1.0)
        with self.assertRaises(CheckpointError):
            plan_shards(weights)

    def test_deterministic_order(self):
        first = save_weights(self.out, self.data, max_shard_bytes=12)
        second = save_weights(self.root / "other", dict(reversed(self.data.items())), max_shard_bytes=12)
        self.assertEqual(first.shards, second.shards)
        self.assertEqual(first.digests, second.digests)
        for file in self.out.iterdir():
            self.assertEqual(file.read_bytes(), (second.path / file.name).read_bytes())

    def test_changes_detected(self):
        receipt = save_weights(self.out, self.data, max_shard_bytes=12)
        file = self.out / receipt.shards[-1].filename
        data = bytearray(file.read_bytes())
        data[-1] ^= 128
        file.write_bytes(data)
        with self.assertRaisesRegex(CheckpointError, "bytes changed"):
            receipt.verify()

    def test_reject_and_clean(self):
        failures = (
            {"names": {}},
            {"names": {"bad": "absent"}},
            {"names": {"__metadata__": "empty"}},
            {"names": {1: "empty"}},
            {"metadata": {"x": 2}},
            {"max_shard_bytes": True},
            {"max_shard_bytes": 11},
            {"limits": WeightLimits(max_tensors=2)},
            {"limits": WeightLimits(max_headers_total=10)},
            {"limits": WeightLimits(max_payload=10)},
            {"limits": WeightLimits(max_shards=2), "max_shard_bytes": 12},
            {"limits": WeightLimits(max_index_bytes=10), "max_shard_bytes": 12},
        )
        for options in failures:
            with self.subTest(options=options), self.assertRaises(CheckpointError):
                save_weights(self.out, self.data, **options)
            self.assertEqual(list(self.root.iterdir()), [])

    def test_resized_mutable_data(self):
        for new_size in (1, 10):
            payload = bytearray(3)
            tensor = TensorData("U8", (3,), payload)
            payload[:] = bytearray(new_size)
            with self.assertRaises(CheckpointError):
                save_weights(self.out, {"x": tensor}, chunk_bytes=2)
            self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
