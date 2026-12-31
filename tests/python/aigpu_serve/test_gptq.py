# SPDX-License-Identifier: Apache-2.0
"""Compare grouped, transposed and reordered GPTQ checkpoints with explicit dense weights."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_sdk.weights import WeightStore
from aigpu_serve import (Decoder, Filters, InvalidModel, ModelConfig, ModelOptions,
                         Request, Sampling, Storage)
from aigpu_serve.deployment import LocalCheckpoint
from aigpu_serve.lowbit.layout import Packing
from aigpu_serve.lowbit.unpack import unpack
from aigpu_serve.parameters import SafeWeights
from aigpu_serve.prefill import ModelIdentity

from packed_fixture import data_for, pack_codes, tensor, write


QUERY = "model.layers.0.self_attn.q_proj."
PROJECTION = QUERY + "weight"


class PackedWeights(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_low_first_oracle_all_windows(self):
        rng = np.random.default_rng(789)
        for width in (2, 3, 4, 8):
            codes = rng.integers(0, 1 << width, size=(5, 99))
            packed = pack_codes(codes, width)
            self.assertTrue((packed < 0).any())
            for start in range(99):
                first, shift = divmod(start * width, 32)
                for stop in {start + 1, min(start + 32, 99), 99}:
                    last = (stop * width + 31) // 32
                    result = unpack(packed[:, first:last], width, stop - start, offset=shift)
                    np.testing.assert_array_equal(result, codes[:, start:stop])

    def test_all_widths_and_formats_recover_every_tensor(self):
        for bits in (2, 3, 4, 8):
            for legacy in (True, False):
                data, packed, dense = data_for(bits=bits, legacy=legacy, group=1 if legacy else 5,
                                               index=legacy, scale_type="BF16" if legacy else "F16")
                path = self.root / f"{bits}-{legacy}"
                write(path, data, packed)
                with SafeWeights.open(path, storage=Storage(chunk_bytes=64, cache_bytes=0)) as source:
                    self.assertGreater(len(source.shards), 1)
                    self.assertEqual(source.stats().reads, 0)
                    self.assertEqual(source.manifest.unused, ())
                    self.assertEqual(len(source.packed_names), 15)
                    for key, expected in dense.items():
                        actual = np.concatenate([value for _, value in source.tiles(key)])
                        np.testing.assert_array_equal(actual, expected, err_msg=key)
                    stats = source.audit(scan=True)
                    self.assertLessEqual(stats.largest_read, 64)
                    self.assertGreater(stats.encoded_bytes, 0)
                    self.assertEqual(stats.resident_bytes, 0)

    def test_one_word_budget_and_boundary_zero_points(self):
        data, packed, dense = data_for(group=1, bits=3, index=True, only={PROJECTION})
        path = self.root / "partial"
        write(path, data, packed)
        storage = Storage(chunk_bytes=64, cache_bytes=64)
        observed = []
        real = WeightStore.matrix_array

        def matrix(store, name, **options):
            region = store.matrix_region(name, **options)
            self.assertLessEqual(region.nbytes, storage.chunk_bytes)
            observed.append((name, region.nbytes))
            return real(store, name, **options)

        with SafeWeights.open(path, storage=storage) as source:
            with patch.object(WeightStore, "matrix_array", matrix):
                offset, row = next(source.tiles(PROJECTION, 10, 11))
            self.assertEqual(offset, 10)
            self.assertFalse(row.flags.writeable)
            np.testing.assert_array_equal(row[0], dense[PROJECTION][10])
            self.assertEqual(observed.count((QUERY + "qzeros", 48)), 2)
            expected = sum(nbytes for _, nbytes in observed) + 12 * 4
            self.assertEqual(source.stats().encoded_bytes, expected)
            next(source.tiles(PROJECTION, 10, 11))
            self.assertEqual(source.stats().hits, 1)
            self.assertEqual(source.stats().encoded_bytes, expected)
            self.assertEqual(source.packed_names, (PROJECTION,))

    def test_activation_order_and_per_channel_groups(self):
        data, packed, dense = data_for("qwen2_moe", bits=8, group=-1, index=False, head=False,
                                       tie_word_embeddings=True)
        path = self.root / "per-channel"
        write(path, data, packed)
        with SafeWeights.open(path, storage=Storage(chunk_bytes=96)) as source:
            self.assertTrue(source.inventory.aliases)
            self.assertEqual(source.manifest.types["GPTQ_V2_8"],
                             sum(dense[name].size for name in source.packed_names))
            x = np.ones((1, 12), dtype=np.float32)
            section = source.linear(QUERY[:-1], x, start=3, stop=7)
            reference = (x @ dense[PROJECTION].T + dense[QUERY + "bias"])[:, 3:7]
            np.testing.assert_allclose(section, reference, atol=2e-7)
            source.audit(scan=True)

    def test_dense_identity_and_native_eligible_decoder(self):
        for family in ("llama", "qwen2_moe", "deepseek_v2"):
            data, packed, dense = data_for(family, bits=3, group=5, index=True)
            path = self.root / family
            write(path, data, packed)
            config = ModelConfig.from_dict(data)
            policy = Storage(chunk_bytes=128, cache_bytes=2048)
            options = ModelOptions(page_size=3, latent_cache=family == "deepseek_v2")
            with Decoder.open(path, storage=policy, options=options) as model, \
                    Decoder.from_arrays(config, dense, storage=policy, options=options) as reference:
                self.assertEqual(ModelIdentity.measure(model), ModelIdentity.measure(reference))
                jobs = [Request(str(i), (1, 2, i + 4), Sampling(max_tokens=4, top_logprobs=2,
                                filters=Filters(temperature=0))) for i in range(2)]
                with model.engine(pages=8) as engine, reference.engine(pages=8) as other:
                    for actual, gold in zip(engine.generate(jobs), other.generate(jobs), strict=True):
                        self.assertEqual(actual.require_success().tokens, gold.require_success().tokens)
                        self.assertEqual(actual.choices, gold.choices)
                stats = model.weights.stats()
                self.assertGreater(stats.evictions, 0)
                self.assertLessEqual(stats.peak_bytes, policy.cache_bytes)

    def test_reject_layout_variants(self):
        data, packed, _ = data_for(only={PROJECTION})
        packing = Packing.parse(data)
        self.assertIsNone(Packing.parse({}))
        for option in ({"bits": 5}, {"group_size": 0}, {"desc_act": 1}, {"symmetric": "false"}):
            with self.assertRaises(InvalidModel):
                replace(packing, **option)
        for attr in ({"pack_dtype": "int8"}, {"use_marlin": True}, {"dynamic": {"x": {}}},
                     {"format": "gptq"}, {"checkpoint_format": "marlin"}, {"bits": False}):
            with self.assertRaises(InvalidModel):
                Packing.parse({"quantization_config": {**data["quantization_config"], **attr}})
        config = data["quantization_config"].copy()
        del config["checkpoint_format"]
        self.assertTrue(Packing.parse({"quantization_config": config}).legacy)

    def test_strict_component_validation_before_any_read(self):
        data, packed, dense = data_for(only={PROJECTION})
        bad = [
            {**packed, PROJECTION: tensor(dense[PROJECTION])},
            {**packed, QUERY + "qzeros": tensor(np.zeros((3, 12), np.int32))},
            {**packed, QUERY + "qweight": tensor(np.zeros((2, 12), np.float32))},
            {**packed, QUERY + "g_idx": tensor(np.zeros(11, np.int32))},
            {**packed, "model.norm.qweight": packed[QUERY + "qweight"]},
            {name: tensor(x) for name, x in dense.items()},
        ]
        for field in ("qweight", "qzeros", "scales", "g_idx"):
            bad.append({k: v for k, v in packed.items() if k != QUERY + field})
        for i, parts in enumerate(bad):
            root = self.root / str(i)
            write(root, data, parts)
            with patch.object(WeightStore, "array", side_effect=AssertionError("read payload")), \
                    patch.object(WeightStore, "matrix_array", side_effect=AssertionError("read matrix")):
                with self.subTest(index=i), self.assertRaises(InvalidModel):
                    SafeWeights.open(root, storage=Storage(strict=False))

    def test_scan_rejects_semantically_bad_payloads(self):
        data, packed, _ = data_for(only={PROJECTION}, legacy=True)
        changes = [
            ("scales", np.zeros((3, 12), np.float32)),
            ("scales", np.full((3, 12), np.finfo(np.float32).max, np.float32)),
            ("g_idx", np.zeros(12, np.int32)),
            ("g_idx", np.full(12, -1, np.int32)),
            ("g_idx", np.full(12, 3, np.int32)),
            ("qzeros", pack_codes(np.full((3, 12), 7), 3)),
            ("qweight", np.full((2, 12), -1, np.int32)),
            ("qzeros", np.full((3, 2), -1, np.int32)),
        ]
        for i, (field, value) in enumerate(changes):
            path = self.root / str(i)
            write(path, data, {**packed, QUERY + field: tensor(value)})
            with self.subTest(field=field, index=i), SafeWeights.open(path) as source:
                self.assertEqual(source.audit().reads, 0)
                with self.assertRaises(InvalidModel):
                    source.audit(scan=True)

    def test_inspect_and_changed_shard(self):
        data, packed, _ = data_for(only={PROJECTION})
        root = self.root / "one"
        write(root, data, packed, shard=1 << 20)
        source = LocalCheckpoint(root)
        brief = source.inspect()
        self.assertEqual(brief["packing"]["projections"], 1)
        self.assertNotIn("names", brief["packing"])
        report = source.inspect(scan=True, inventory=True)
        self.assertEqual(report["packing"]["names"], (PROJECTION,))
        with source.weights() as weights:
            file, = root.glob("*.safetensors")
            with file.open("ab") as output:
                output.write(b"x")
            with self.assertRaises(InvalidModel):
                weights.get(PROJECTION)


if __name__ == "__main__":
    unittest.main()
