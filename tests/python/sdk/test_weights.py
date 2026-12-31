# SPDX-License-Identifier: Apache-2.0
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from aigpu_sdk import safetensors_io as st
from aigpu_sdk.safetensors_io import (
    SafetensorsError, pack_bf16, pack_f16, pack_f32, pack_i8, write_safetensors,
)
from aigpu_sdk.weights import CheckpointError, WeightLimits, open_weights


class CheckpointRead(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / "model.safetensors"
        self.index = self.root / "model.safetensors.index.json"
        self.data = {
            "f": ("F32", (2, 2), pack_f32([1, -2, 0, 3])),
            "f16": ("F16", (2,), pack_f16([0.25, -2])),
            "bf": ("BF16", (1, 3), pack_bf16([-0.0, 4, float("inf")])),
            "fp8": ("F8_E4M3", (4,), bytes([0, 0x38, 0xfe, 0x7f])),
            "i": ("I8", (2, 1), pack_i8([-128, 127])),
            "u": ("U8", (), b"\xff"),
            "zero": ("I8", (1, 0, 5), b""),
        }

    def write(self):
        write_safetensors(self.file, self.data, metadata={"format": "pt"})

    def sharded(self):
        names = ("a.safetensors", "b.safetensors")
        mapping = {key: names[i % 2] for i, key in enumerate(self.data)}
        for shard in names:
            local = {k: self.data[k] for k, v in mapping.items() if v == shard}
            write_safetensors(self.root / shard, local, {"format": "pt", "file": shard})
        size = sum(len(v[2]) for v in self.data.values())
        record = {"weight_map": mapping, "metadata": {"total_size": size, "source": "test"}}
        self.index.write_text(json.dumps(record))
        return record

    def test_dtypes_and_bits(self):
        self.write()
        with open_weights(self.root) as weights:
            self.assertEqual(weights.metadata, {"format": "pt"})
            self.assertEqual(weights.index_metadata, {})
            self.assertEqual(weights.path, self.file)
            self.assertEqual(len(weights), len(self.data))
            self.assertEqual(weights.keys(), tuple(sorted(self.data)))
            self.assertIn("u", weights)
            self.assertNotIn("bad", weights)
            for name in weights:
                self.assertEqual(weights.info(name).shape, self.data[name][1])
                self.assertEqual(weights.raw(name), self.data[name][2])
                self.assertEqual(weights.sha256(name), hashlib.sha256(self.data[name][2]).hexdigest())
            expected = {
                "f": np.array([[1, -2], [0, 3]], dtype=np.float32),
                "f16": np.array([0.25, -2], dtype=np.float16),
                "bf": np.array([[-0.0, 4, np.inf]], dtype=np.float32),
                "fp8": np.array([0, 1, -448, np.nan], dtype=np.float32),
                "i": np.array([[-128], [127]], dtype=np.int8),
                "u": np.array(255, dtype=np.uint8),
                "zero": np.empty((1, 0, 5), dtype=np.int8),
            }
            arrays = weights.arrays()
            for key, value in expected.items():
                np.testing.assert_array_equal(arrays[key], value, strict=True)
            self.assertTrue(np.signbit(arrays["bf"][0, 0]))
            arrays["i"][0, 0] = 0
            self.assertEqual(weights.array("i")[0, 0], -128)
            with self.assertRaises(KeyError):
                weights.raw("missing")
        self.assertTrue(weights.closed)
        weights.close()
        self.assertEqual(arrays["f"][0, 0], 1)
        for access in [lambda: weights.raw("u"), lambda: weights.arrays([]), weights.__enter__]:
            with self.assertRaisesRegex(CheckpointError, "closed"):
                access()

    def test_exact_bf16_nan_payload(self):
        write_safetensors(self.file, {"n": ("BF16", (1,), b"\x81\x7f")})
        with open_weights(self.file) as weights:
            self.assertEqual(weights.array("n").view("<u4")[0], 0x7f810000)

    def test_masks_and_accumulators(self):
        integers = (-(1 << 31), -1, 0, (1 << 31) - 1)
        mask = (True, False, True, True)
        write_safetensors(self.file, {
            "acc": ("I32", (4,), st.encode_tensor_bytes("I32", integers)),
            "keep": ("BOOL", (4,), st.encode_tensor_bytes("BOOL", mask)),
        })
        with open_weights(self.file) as w:
            self.assertEqual(st.unpack_i32(w.raw("acc")), integers)
            self.assertEqual(st.unpack_bool(w.raw("keep")), mask)
            np.testing.assert_array_equal(w.array("acc"), np.array(integers, dtype=np.int32), strict=True)
            np.testing.assert_array_equal(w.array("keep"), np.array(mask), strict=True)
        with st.open_safetensors(self.file) as f:
            self.assertEqual(f.tensor_floats("acc"), tuple(map(float, integers)))
            self.assertEqual(f.tensor_floats("keep"), tuple(map(float, mask)))
        with self.assertRaises(TypeError):
            st.pack_bool([1])
        with self.assertRaises(TypeError):
            st.pack_i32([False])
        with self.assertRaises(ValueError):
            st.pack_i32([1 << 31])
        with self.assertRaises(SafetensorsError):
            st.unpack_i32(b"\0")
        with self.assertRaises(SafetensorsError):
            st.unpack_bool(b"\x02")
        write_safetensors(self.file, {"keep": ("BOOL", (2,), b"\1\2")})
        with open_weights(self.file) as w, self.assertRaises(CheckpointError):
            w.array("keep")

    def test_sharded_metadata_and_regions(self):
        self.sharded()
        with open_weights(self.root) as weights:
            self.assertEqual(weights.metadata, {"format": "pt"})
            self.assertEqual(weights.index_metadata["source"], "test")
            self.assertEqual(weights.nbytes, weights.index_metadata["total_size"])
            self.assertEqual(weights.shards, ("a.safetensors", "b.safetensors"))
            self.assertEqual(weights.shard_metadata("f16")["file"], "b.safetensors")
            with self.assertRaises(TypeError):
                weights.metadata["format"] = "tf"
            subset = weights.arrays(["i", "f"])
            self.assertEqual(list(subset), ["i", "f"])
            region = weights.region("f", rows=(1, 2))
            self.assertEqual(region.offset, weights.region("f").offset + 8)
            self.assertEqual(region.shape, (1, 2))
            self.assertEqual(weights.raw("f", rows=(1, 2)), pack_f32([0, 3]))
            np.testing.assert_array_equal(weights.array("f", rows=(1, 2)), [[0, 3]])
            self.assertEqual(weights.raw("f", rows=(1, 1)), b"")
            for rows in [(True, 2), (-1, 2), (2, 1), [0, 1], (1, 3), "12"]:
                with self.assertRaises(CheckpointError):
                    weights.array("f", rows=rows)
            with self.assertRaises(CheckpointError):
                weights.region("u", rows=(0, 1))
            with self.assertRaises(CheckpointError):
                weights.arrays(["i", "i"])
            with self.assertRaises(CheckpointError):
                weights.arrays("f")

    def test_streaming_and_byte_limits(self):
        self.write()
        with open_weights(self.file, limits=WeightLimits(max_read=8)) as weights:
            self.assertEqual(weights.raw("bf"), self.data["bf"][2])
            self.assertEqual(weights.array("f", rows=(0, 1)).nbytes, 8)
            self.assertEqual(list(map(len, weights.chunks("f"))), [8, 8])
            self.assertEqual(b"".join(weights.chunks("f", chunk_bytes=5)), self.data["f"][2])
            self.assertEqual(weights.sha256("f"), hashlib.sha256(self.data["f"][2]).hexdigest())
            for action in (lambda: weights.raw("f"), lambda: weights.array("bf"),
                           lambda: weights.arrays(["i", "f16", "u", "bf"])):
                with self.assertRaisesRegex(CheckpointError, "max_read"):
                    action()
            with self.assertRaises(CheckpointError):
                list(weights.chunks("u", chunk_bytes=0))

    def test_size_limits(self):
        self.sharded()
        for key in ("max_index_bytes", "max_tensors", "max_payload", "max_shards",
                    "max_header_bytes", "max_headers_total"):
            with self.subTest(key=key), self.assertRaises(CheckpointError):
                open_weights(self.index, limits=WeightLimits(**{key: 1}))
        for value in (-1, 0, 1.0, True):
            with self.assertRaises(CheckpointError):
                WeightLimits(max_read=value)
        with self.assertRaises(CheckpointError):
            WeightLimits(max_header_bytes=1 << 30)

    def test_index_checks_all_shards(self):
        record = self.sharded()
        for update in ({"metadata": {"total_size": 1}}, {"metadata": {"total_size": False}},
                       {"weight_map": {}}, {"weight_map": {"missing": "a.safetensors"}},
                       {"weight_map": {"i": "../a.safetensors"}}, {"other": "ignored"},
                       {"metadata": {"name": []}}, {"metadata": {"size": float("inf")}}):
            with self.subTest(update=update), self.assertRaises(CheckpointError):
                self.index.write_text(json.dumps({**record, **update}))
                open_weights(self.index)
        self.index.write_text('{"weight_map":{"i":"a.safetensors","i":"b.safetensors"}}')
        with self.assertRaisesRegex(CheckpointError, "duplicate"):
            open_weights(self.root)
        self.sharded()
        (self.root / "b.safetensors").write_bytes(b"bad")
        with self.assertRaises(SafetensorsError):
            open_weights(self.index)

    def test_file_change_rejected(self):
        self.write()
        link = self.root / "alias.safetensors"
        link.symlink_to(self.file)
        with self.assertRaises(OSError):
            open_weights(link)
        with open_weights(self.file) as weights:
            next_file = self.root / "next.safetensors"
            write_safetensors(next_file, self.data, metadata={"format": "pt"})
            next_file.replace(self.file)
            with self.assertRaisesRegex(CheckpointError, "changed"):
                weights.raw("u")

    def test_ambiguous_directory(self):
        with self.assertRaises(CheckpointError):
            open_weights(self.root)
        self.sharded()
        self.write()
        with self.assertRaises(CheckpointError):
            open_weights(self.root)


if __name__ == "__main__":
    unittest.main()
