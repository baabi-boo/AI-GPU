# SPDX-License-Identifier: Apache-2.0

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_sdk.safetensors_io import TensorData, encode_tensor_bytes, write_safetensors
from aigpu_serve import (ArrayWeights, Closed, Decoder, InvalidModel, InvalidRequest,
                         ModelConfig, ModelOptions, NumericalError, ResourceLimit, Storage)
from aigpu_serve.adapters import (Adapter, AdapterLimits, Blend, Factors, OverlayWeights,
                                  compress, concatenate, load_peft, save_peft)
from aigpu_serve.inventory import EMBEDDINGS, HEAD

from adapter_fixture import make_adapter, merged
from model_fixture import arrays, base, untiled


Q = "model.layers.0.self_attn.q_proj"
V = "model.layers.0.self_attn.v_proj"
OTHER = "model.layers.1.self_attn.q_proj"


class LowRank(unittest.TestCase):
    def setUp(self):
        self.config = ModelConfig.from_dict(base())
        self.first = make_adapter(self.config, rank=2, targets=[Q, V])
        self.second = make_adapter(self.config, rank=3, targets=[OTHER, Q], stabilized=True, seed=119)
        self.blend = Blend([(self.first, -1.25), (self.second, .75)])

    def test_immutable_snapshot(self):
        a = np.ones((3, 12), np.float64)
        b = np.eye(12, 3, dtype=np.float16)
        pair = Factors(a, b, 2, True)
        a[:] = b[:] = 0
        self.assertEqual(pair.a.sum(), 36)
        self.assertEqual(pair.b.sum(), 3)
        with self.assertRaises(ValueError):
            pair.b.setflags(write=True)
        view = pair.a
        view.shape = (2, 18)
        view.dtype = np.uint8
        np.testing.assert_array_equal(pair.a, np.ones((3, 12), dtype=np.float32))
        source = {Q: pair}
        snapshot = Adapter(self.config, source, base_model="example")
        source.clear()
        self.assertEqual(len(snapshot), 1)
        self.assertEqual(snapshot.parameters, 72)
        self.assertEqual(snapshot[Q].shape, (12, 12))
        self.assertEqual(snapshot.describe(detailed=True)["targets"][0]["rank"], 3)
        with self.assertRaises(TypeError):
            snapshot.factors[V] = pair
        with self.assertRaises(InvalidModel):
            snapshot.verify(self.config, base_model="other")
        with self.assertRaises(InvalidModel):
            snapshot.verify(replace(self.config, context=42))

    def test_fingerprint(self):
        forward = self.first
        reversed_names = Adapter(self.config, dict(reversed(list(forward.factors.items()))))
        self.assertEqual(forward.fingerprint, reversed_names.fingerprint)
        named = make_adapter(self.config, targets=[Q, V], base_model="named")
        self.assertNotEqual(forward.fingerprint, named.fingerprint)
        self.assertNotEqual(Blend.single(named).fingerprint, Blend.single(named, coefficient=-1).fingerprint)
        self.assertNotEqual(self.blend.fingerprint, Blend(reversed(self.blend.terms)).fingerprint)
        self.assertEqual(Blend.single(named).base_model, "named")

    def test_malformed_factors(self):
        a, b = self.first[Q].a, self.first[Q].b
        for av, bv in [(a.astype("i8"), b), (a, b[:, :1]), (a[0], b),
                       (a[:, :0], b), (a, [[1]]), (a[:, :, None], b)]:
            with self.assertRaises(InvalidModel):
                Factors(av, bv, 1)
        with self.assertRaises(NumericalError):
            Factors(a, b * np.nan, 1)
        with self.assertRaises(NumericalError):
            Factors(np.full_like(a, 1e300, dtype=np.float64), b, 1)
        for av in (True, -1, np.nan, np.inf):
            with self.assertRaises(InvalidRequest):
                Factors(a, b, av)
        for mapping in ({}, {Q: self.first[V]}, {Q: None}, {"model.norm": self.first[Q]},
                        {"missing": self.first[Q]}):
            with self.assertRaises(InvalidModel):
                Adapter(self.config, mapping)

    def test_quotas(self):
        for settings in ({"max_rank": 1}, {"max_bytes": self.first.nbytes - 1}, {"max_modules": 1}):
            with self.assertRaises(ResourceLimit):
                Adapter(self.config, self.first.factors, limits=AdapterLimits(**settings))
        with self.assertRaises(ResourceLimit):
            Blend(self.blend.terms, limits=AdapterLimits(max_mix=1))
        with self.assertRaises(InvalidRequest):
            AdapterLimits(read_bytes=True)
        with self.assertRaises(InvalidRequest):
            Blend([])
        for coeff in (0, False, 1e50, np.inf):
            with self.assertRaises(InvalidRequest):
                Blend.single(self.first, coefficient=coeff)
        other = make_adapter(replace(self.config, context=18), targets=[Q])
        with self.assertRaises(InvalidModel):
            Blend([(self.first, 1), (other, 1)])
        with self.assertRaises(InvalidModel):
            Blend([(make_adapter(self.config, targets=[V], base_model=n), 1) for n in ("a", "b")])

    def test_overlay_private_tiled_reference(self):
        values = arrays(self.config)
        previous = {k: v.copy() for k, v in values.items()}
        expected = merged(values, self.blend.terms)
        source_storage = Storage(chunk_bytes=68)
        result_storage = Storage(chunk_bytes=132, cache_bytes=264)
        with ArrayWeights(self.config, values, storage=source_storage) as source:
            with OverlayWeights(source, self.blend, storage=result_storage,
                                limits=AdapterLimits(workspace=20)) as view:
                for name, val in expected.items():
                    merged_tiles = np.concatenate([v for _, v in view.tiles(name)])
                    np.testing.assert_allclose(merged_tiles, val, rtol=1e-5, atol=8e-8)
                self.assertGreater(view.adapted_tiles, 3)
                self.assertGreater(view.adapted_elements, 100)
                logits = view.linear(Q, np.eye(12, dtype="f4"), start=2, stop=10)
                np.testing.assert_allclose(logits, expected[Q + ".weight"][2:10].T, atol=1e-7)
                self.assertLessEqual(view.audit(scan=True).peak_bytes, 264)
            self.assertFalse(source.closed)
            for name, val in previous.items():
                np.testing.assert_array_equal(values[name], val)
                np.testing.assert_array_equal(np.concatenate([v for _, v in source.tiles(name)]), val)

    def test_alias_and_scope(self):
        config = replace(self.config, tied=True)
        values = arrays(config)
        src = ArrayWeights(config, values)
        for module in ("lm_head", "model.embed_tokens", Q):
            update = Blend.single(make_adapter(config, targets=[module]))
            with OverlayWeights(src, update) as view:
                expected = merged(values, update.terms)
                self.assertEqual(view.config.tied, module == Q)
                for k in (EMBEDDINGS, HEAD):
                    np.testing.assert_allclose(view.get(k), expected[k], atol=1e-7)
        with self.assertRaises(InvalidModel):
            OverlayWeights(src, self.blend)
        with OverlayWeights(src, update, storage=Storage(cache_bytes=4096)) as view:
            view.get(HEAD)
            src.close()
            self.assertTrue(view.closed)
            with self.assertRaises(Closed):
                view.get(HEAD)

    def test_real_decoders(self):
        ids = (3, 2, 1, 7, 2, 8, 12, 18)
        for family in ("llama", "qwen2", "deepseek_v2", "qwen2_moe"):
            config = ModelConfig.from_dict(base(family))
            values = arrays(config)
            blend = Blend.single(make_adapter(config, rank=None))
            expected = merged(values, blend.terms)
            options = ModelOptions(page_size=3, latent_cache=family == "deepseek_v2")
            with ArrayWeights(config, values) as src:
                with Decoder(OverlayWeights(src, blend), options=options) as model:
                    result = model.logits(ids, chunk=3)
            with Decoder.from_arrays(config, expected) as reference:
                np.testing.assert_allclose(result, reference.logits(ids), atol=3e-6, rtol=1e-4)
            if family == "llama":
                np.testing.assert_allclose(result, untiled(expected, ids, 3, config.epsilon),
                                           atol=3e-6, rtol=1e-4)

    def test_concatenate(self):
        exact = concatenate(self.blend)
        self.assertEqual(exact[Q].rank, 5)
        self.assertEqual(exact[V].rank, 2)
        values = arrays(self.config)
        oracle = merged(values, self.blend.terms)
        for k, v in merged(values, [(exact, 1)]).items():
            np.testing.assert_allclose(v, oracle[k], atol=1e-7)
        with self.assertRaises(ResourceLimit):
            concatenate(self.blend, limits=AdapterLimits(max_rank=4))
        with self.assertRaises(ResourceLimit):
            concatenate(self.blend, limits=AdapterLimits(max_bytes=exact.nbytes - 1))

    def test_compression_error(self):
        stats = compress(self.blend, 1)
        self.assertGreater(stats.relative_error, 0.)
        original = concatenate(self.blend)
        for report in stats.estimates:
            raw = original[report.module]
            delta = raw.b.astype("f8") @ raw.a.astype("f8")
            sigma = np.linalg.svd(delta, compute_uv=False)
            best = np.linalg.norm(sigma[1:])
            self.assertAlmostEqual(report.largest_discarded, sigma[1], places=6)
            updated = stats.adapter[report.module]
            self.assertAlmostEqual(np.linalg.norm(delta - updated.b @ updated.a), best, places=6)
            self.assertAlmostEqual(report.relative_error, best / np.linalg.norm(delta), places=6)
        with self.assertRaises(InvalidModel):
            compress(self.blend, 1, max_relative_error=.001)
        with self.assertRaises(ResourceLimit):
            compress(self.blend, 1, limits=AdapterLimits(workspace=15))
        with patch("numpy.linalg.svd", side_effect=np.linalg.LinAlgError):
            with self.assertRaises(NumericalError):
                compress(self.blend, 4)

    def test_zero_and_overcomplete(self):
        pair = self.first[Q]
        zero = Adapter(self.config, {Q: Factors(pair.a, pair.b, 0.)})
        stats = compress(Blend.single(zero), 4, max_relative_error=0)
        self.assertEqual(stats.relative_error, 0.)
        self.assertEqual(stats.estimates[0].relative_error, 0.)
        original = make_adapter(self.config, targets=[V], rank=15)
        result = compress(Blend.single(original), 15, max_relative_error=0)
        self.assertEqual(result.adapter.rank, 4)
        values = arrays(self.config)
        expected = merged(values, [(original, 1.)])
        np.testing.assert_allclose(merged(values, [(result.adapter, 1.)])[V + ".weight"],
                                   expected[V + ".weight"], atol=1e-7)

    def test_single_rank_workspace_and_scale_loss(self):
        pair = Factors(np.full((1, 12), 2. ** 127), np.full((12, 1), 2. ** -126), 2. ** -25)
        blend = Blend.single(Adapter(self.config, {Q: pair}))
        with self.assertRaisesRegex(NumericalError, "underflow"):
            concatenate(blend)
        with self.assertRaises(ResourceLimit):
            compress(blend, 1, limits=AdapterLimits(workspace=631))
        result = compress(blend, 1, limits=AdapterLimits(workspace=632))
        out = result.adapter[Q]
        np.testing.assert_allclose(out.b @ out.a, np.full((12, 12), 2. ** -24), rtol=2e-7)

    def test_nonfinite_delta(self):
        bad = Adapter(self.config, {Q: Factors(np.full((2, 12), 1e30), np.full((12, 2), 1e30), 2)})
        with ArrayWeights(self.config, arrays(self.config)) as src:
            with OverlayWeights(src, Blend.single(bad)) as view:
                with self.assertRaises(NumericalError):
                    view.get(Q + ".weight")
                self.assertEqual(view.stats().resident_bytes, 0)
            with OverlayWeights(src, self.blend, limits=AdapterLimits(workspace=1)) as view:
                with self.assertRaises(ResourceLimit):
                    view.get(Q + ".weight")


class Peft(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = ModelConfig.from_dict(base())

    def _write(self, *, dtype="F16"):
        data = dict(peft_type="LORA", r=2, lora_alpha=6, target_modules=["q_proj", "v_proj"],
                    layers_to_transform=[0], rank_pattern={"q_proj": 3},
                    alpha_pattern={"self_attn.q_proj": 2.5}, use_rslora=True)
        self._config(data)
        factors = {}
        rng = np.random.default_rng(24)
        for module, shape, r in ((Q, (12, 12), 3), (V, (4, 12), 2)):
            for axis, dims in (("A", (r, shape[1])), ("B", (shape[0], r))):
                values = rng.integers(0, 8, size=dims)
                name = f"base_model.model.{module}.lora_{axis}.weight"
                factors[name] = TensorData(dtype, dims, encode_tensor_bytes(dtype, values.ravel().tolist()))
        self._payload(factors)
        return data, factors

    def _payload(self, factors):
        write_safetensors(self.root / "adapter_model.safetensors", factors)

    def _config(self, data):
        (self.root / "adapter_config.json").write_text(json.dumps(data))

    def test_varied_types(self):
        for dtype in ("F16", "BF16", "F32"):
            self._write(dtype=dtype)
            result = load_peft(self.root, self.config, limits=AdapterLimits(read_bytes=48))
            self.assertEqual(result[Q].alpha, 2.5)
            self.assertEqual(result[Q].rank, 3)
            self.assertAlmostEqual(result[V].scale, 6 / np.sqrt(2))
            self.assertEqual(set(result), {Q, V})
        self._write(dtype="I8")
        with self.assertRaises(InvalidModel):
            load_peft(self.root, self.config)

    def test_config_failures(self):
        data, _ = self._write()
        for change in ({"r": 0}, {"use_dora": True}, {"lora_bias": True}, {"fan_in_fan_out": True},
                       {"lora_alpha": True}, {"rank_pattern": {"bad": 5}}, {"bias": "lora_only"},
                       {"alpha_pattern": {Q: 1, "q_proj": 2}}, {"layers_to_transform": [0, 1]},
                       {"layers_to_transform": []}, {"layers_pattern": "other"},
                       {"target_modules": ["q_proj", "q_proj"]}, {"target_modules": ".*"},
                       {"target_modules": ["q_proj", "missing"]}, {"modules_to_save": ["lm_head"]},
                       {"exclude_modules": [V]}, {"peft_type": "IA3"}, {"unknown_flag": False},
                       {"task_type": "SEQ_CLS"}, {"use_rslora": 1}, {"base_model_name_or_path": 2}):
            self._config({**data, **change})
            with self.subTest(change=change), self.assertRaises(InvalidModel):
                load_peft(self.root, self.config)

    def test_shape_inventory(self):
        data, factors = self._write()
        key = next(iter(factors))
        for params in ({k: v for k, v in factors.items() if k != key},
                       {**factors, "extra": factors[key]},
                       {**factors, key: TensorData("F16", (36,), factors[key].data)}):
            self._payload(params)
            with patch("aigpu_sdk.weights.WeightStore.array", side_effect=AssertionError):
                with self.assertRaises(InvalidModel):
                    load_peft(self.root, self.config)
        self._payload(factors)
        with self.assertRaises(ResourceLimit):
            load_peft(self.root, self.config, limits=AdapterLimits(read_bytes=47))
        with self.assertRaises(ResourceLimit):
            load_peft(self.root, self.config, limits=AdapterLimits(max_bytes=143))
        with self.assertRaises(InvalidModel):
            load_peft(self.root, self.config, base_model="missing")
        self._config({**data, "layers_to_transform": 0, "layers_pattern": ["layers"]})
        self.assertEqual(len(load_peft(self.root, self.config)), 2)
        (self.root / "adapter_model.safetensors.index.json").write_text("{}")
        with self.assertRaises(InvalidModel):
            load_peft(self.root, self.config)

    def test_round_trip(self):
        adapter = make_adapter(self.config, rank=None, targets=None, base_model="demo/llama")
        for dest, size in [("single", None), ("split", 300)]:
            path = save_peft(self.root / dest, adapter, shard_bytes=size)
            self.assertTrue((path / ("adapter_model.safetensors" if size is None else
                                    "adapter_model.safetensors.index.json")).is_file())
            loaded = load_peft(path, self.config, base_model="demo/llama")
            self.assertEqual(adapter.fingerprint, loaded.fingerprint)
            for name, original in adapter.factors.items():
                np.testing.assert_array_equal(original.a, loaded[name].a)
                np.testing.assert_array_equal(original.b, loaded[name].b)
            with self.assertRaises(FileExistsError):
                save_peft(path, adapter)

    def test_unsuccessful_export(self):
        adapter = make_adapter(self.config)
        dest = self.root / "never"
        with patch("aigpu_serve.adapters.export.load_peft", side_effect=InvalidModel("failed recheck")):
            with self.assertRaises(InvalidModel):
                save_peft(dest, adapter)
        self.assertFalse(dest.exists())
        a = make_adapter(self.config, targets=[V], stabilized=True)
        mixed = Adapter(self.config, {V: a[V], Q: adapter[Q]})
        with self.assertRaises(InvalidModel):
            save_peft(dest, mixed)
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
