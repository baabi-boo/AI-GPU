# SPDX-License-Identifier: Apache-2.0
"""Activation-aware GEMM layouts, non-aligned row windows and model parity."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_sdk.weights import WeightStore
from aigpu_serve import Decoder, InvalidModel, ModelConfig, ModelOptions, Storage
from aigpu_serve.deployment import LocalCheckpoint
from aigpu_serve.lowbit import Packing
from aigpu_serve.parameters import SafeWeights

from awq_fixture import awq_data, pack
from model_fixture import untiled
from packed_fixture import tensor, write


QUERY = "model.layers.0.self_attn.q_proj."
KEY = QUERY + "weight"


class ActivationAware(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_literal_word_lane_assignment(self):
        pairs = np.arange(16).reshape(1, 16)
        pair_words = np.array([[0x75316420, 0xFDB9ECA8]], dtype="<u4").view("<i4")
        np.testing.assert_array_equal(pack(pairs), pair_words)
        raw, packed, _ = awq_data(group=8, only={KEY})
        packed[QUERY + "qweight"] = tensor(np.repeat(pair_words, 16, axis=0))
        packed[QUERY + "qzeros"] = tensor(np.array([[0, 0], [-1, -1]], dtype=np.int32))
        packed[QUERY + "scales"] = tensor(np.ones((2, 16), dtype=np.float32))
        path = self.root / "literal"
        write(path, raw, packed)
        with SafeWeights.open(path) as store:
            actual = store.get(KEY)
            self.assertTrue(actual.flags.c_contiguous)
            gold = np.repeat(pairs.T, 16, axis=1)
            gold[:, 8:] -= 15
            np.testing.assert_array_equal(actual, gold)

    def test_all_column_windows_and_scale_types(self):
        for dtype, size in (("F16", 1), ("BF16", 8), ("F32", -1)):
            path = self.root / dtype
            raw, packed, dense = awq_data(scale_type=dtype, group=size, only={KEY})
            write(path, raw, packed, shard=2048)
            with SafeWeights.open(path, storage=Storage(chunk_bytes=320, cache_bytes=0)) as store:
                self.assertEqual(store.stats().encoded_bytes, 0)
                self.assertEqual(store.packed_names, (KEY,))
                self.assertEqual(store.manifest.types["AWQ_GEMM_4"], 256)
                for start in range(16):
                    for stop in range(start + 1, 17):
                        found = np.concatenate([tile for _, tile in store.tiles(KEY, start, stop)])
                        np.testing.assert_array_equal(found, dense[KEY][start:stop])
                self.assertLessEqual(store.stats().largest_read, 320)

    def test_bounded_split_and_repeated_access(self):
        raw, packed, dense = awq_data(group=1)
        path = self.root / "limits"
        write(path, raw, packed)
        calls = []
        original = WeightStore.matrix_array

        def observe(store, name, *, columns):
            calls.append((name.removeprefix(QUERY), columns))
            return original(store, name, columns=columns)

        with SafeWeights.open(path, storage=Storage(chunk_bytes=128, cache_bytes=128)) as store:
            with patch.object(WeightStore, "matrix_array", observe):
                for _ in range(2):
                    offset, tile = next(store.tiles(KEY, 7, 9))
                    self.assertEqual(offset, 7)
                    np.testing.assert_array_equal(tile, dense[KEY][7:9])
            self.assertCountEqual(calls, [("qweight", (0, 2)), ("qzeros", (0, 2)), ("scales", (7, 9))])
            self.assertEqual(store.stats().encoded_bytes, 2 * 128 + 64)
            self.assertEqual(store.stats().hits, 1)
            self.assertEqual(store.stats().largest_read, 128)

    def test_untiled_logits(self):
        ids = (1, 5, 2, 3, 4)
        for tied in (True, False):
            path = self.root / str(tied)
            raw, packed, dense = awq_data(tie_word_embeddings=tied)
            write(path, raw, packed)
            reference = untiled(dense, ids, 2, 1e-5)
            info = LocalCheckpoint(path).inspect(scan=True, inventory=True)
            self.assertEqual(info["packing"]["method"], "awq")
            self.assertEqual(info["packing"]["projections"], 14 + int(not tied))
            with Decoder.open(path, storage=Storage(chunk_bytes=192)) as model:
                np.testing.assert_allclose(model.logits(ids, chunk=2), reference, rtol=1.e-5, atol=1.e-6)

    def test_mixed_storage_with_experts_and_latents(self):
        for family in ("qwen2_moe", "deepseek_v2", "deepseek_v3"):
            raw, packed, dense = awq_data(family, group=8)
            path = self.root / family
            write(path, raw, packed)
            cfg = ModelConfig.from_dict(raw)
            options = ModelOptions(page_size=3, latent_cache=bool(cfg.latent))
            storage = Storage(chunk_bytes=384, cache_bytes=8192)
            with Decoder.open(path, storage=storage, options=options) as model, \
                    Decoder.from_arrays(cfg, dense, options=options, storage=storage) as gold:
                self.assertGreater(len(model.weights.packed_names), 15)
                self.assertTrue(any("experts." in name for name in model.weights.packed_names))
                self.assertEqual(model.weights.manifest.unused, ())
                ids = (1, 7, 9, 6)
                np.testing.assert_array_equal(model.logits(ids, chunk=3), gold.logits(ids, chunk=3))

    def test_reject_other_permutations(self):
        opts = dict(quant_method="awq", bits=4, group_size=8, zero_point=True, version="GEMM")
        plan = Packing.parse({"quantization_config": opts})
        self.assertEqual(plan.format, "awq_gemm")
        self.assertFalse(plan.legacy)
        for field in ({"version": "gemv"}, {"version": "marlin"}, {"version": None}, {"bits": 3},
                      {"zero_point": False}, {"zero_point": 1}, {"backend": "llm-awq"}, {"backend": []},
                      {"desc_act": True}, {"sym": True}, {"format": "gptq"}, {"checkpoint_format": "gemv"},
                      {"pack_dtype": "int16"}, {"group_size": -4}):
            with self.subTest(option=field), self.assertRaises(InvalidModel):
                Packing.parse({"quantization_config": {**opts, **field}})
        for key in ("bits", "group_size", "version", "zero_point"):
            with self.subTest(key=key), self.assertRaises(InvalidModel):
                Packing.parse({"quantization_config": {k: v for k, v in opts.items() if k != key}})

    def test_reject_ambiguous_shapes(self):
        raw, packed, _ = awq_data(only={KEY})
        for i, update in enumerate((
            {QUERY + "qweight": tensor(np.zeros((2, 16), np.int32))},
            {QUERY + "g_idx": tensor(np.zeros(16, np.int32))},
            {QUERY + "qzeros": tensor(np.zeros((2, 16), np.int32))},
            {QUERY + "scales": tensor(np.zeros((2, 2), np.float16))},
        )):
            path = self.root / f"bad-{i}"
            write(path, raw, {**packed, **update})
            with self.subTest(i=i), self.assertRaises(InvalidModel):
                SafeWeights.open(path, storage=Storage(strict=False))
        for i, bad in enumerate((3, 32)):
            altered = {**raw, "quantization_config": {**raw["quantization_config"], "group_size": bad}}
            path = self.root / f"wrong-group-{i}"
            write(path, altered, packed)
            with self.assertRaisesRegex(InvalidModel, "group"):
                SafeWeights.open(path)
        path = self.root / "padded"
        raw["vocab_size"] = 31
        head = packed.pop("lm_head.weight")
        self.assertEqual(head.shape, (32, 16))
        for field in ("qweight", "qzeros", "scales"):
            packed["lm_head." + field] = packed[QUERY + field]
        write(path, raw, packed)
        with self.assertRaisesRegex(InvalidModel, "multiple of eight"):
            SafeWeights.open(path)
