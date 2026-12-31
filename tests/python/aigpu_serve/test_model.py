# SPDX-License-Identifier: Apache-2.0
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_sdk.safetensors_io import (make_deterministic_micro_llama_safetensors, pack_f8_e4m3,
                                      unpack_f8_e4m3, write_safetensors)
from aigpu_sdk.weights import open_weights
from aigpu_serve.config import ModelConfig, read_object
from aigpu_serve.errors import Closed, InvalidModel, InvalidRequest, NumericalError, ResourceLimit
from aigpu_serve.inventory import BlockScale, Inventory
from aigpu_serve.layers import activation, rms_norm
from aigpu_serve.model import Decoder, ModelOptions
from aigpu_serve.parameters import ArrayWeights, SafeWeights, Storage
from aigpu_serve.routing import GroupedExperts, gate_scores, route
from aigpu_serve.scoring import Accumulator, measure, perplexity, rank, score_tokens
from model_fixture import arrays, base, export, untiled


class ConfigTest(unittest.TestCase):
    def test_architectures(self):
        for name in ("llama", "qwen2", "qwen2_moe", "deepseek", "deepseek_v2", "deepseek_v3"):
            cfg = ModelConfig.from_dict(base(name))
            inv = Inventory(cfg)
            plan = inv.summarize()
            self.assertEqual(sum(plan.kinds.values()), plan.parameters)
            self.assertEqual(plan.expanded_bytes, 4 * plan.parameters)
            self.assertEqual(len(plan.layer_bytes), 2)
            self.assertGreater(len(inv.layer(0)), 8)
            self.assertEqual(cfg.geometry().heads, cfg.kv_heads)
            self.assertEqual(cfg.as_record()["family"], name)
            if cfg.mixture:
                self.assertFalse(cfg.uses_experts(0))
                self.assertTrue(cfg.uses_experts(1))
            self.assertTrue(cfg.policy(0).causal)
        cfg = base(architectures=["LlamaForCausalLM"], tie_word_embeddings=True, eos_token_id=[3, 4])
        del cfg["model_type"]
        config = ModelConfig.from_dict(cfg)
        self.assertEqual(config.eos, (3, 4))
        self.assertEqual(Inventory(config).canonical("lm_head.weight"), "model.embed_tokens.weight")
        window = ModelConfig.from_dict(base("qwen2", use_sliding_window=True,
                                            max_window_layers=1, sliding_window=8))
        self.assertEqual(window.windows, (None, 8))

    def test_limits(self):
        for bad in (base(hidden_size=5), base(max_position_embeddings=False), base("other"),
                    base(eos_token_id=23), base(hidden_act="unknown"), base(num_key_value_heads=2),
                    base("deepseek_v3", topk_group=3), base("deepseek", num_experts_per_tok=8),
                    base("llama", architectures=["Qwen2ForCausalLM"]),
                    base("deepseek_v2", qk_rope_head_dim=5),
                    base(layer_types=["full_attention", "unknown"])):
            with self.assertRaises(InvalidModel):
                ModelConfig.from_dict(bad)
        with TemporaryDirectory() as d:
            target = Path(d) / "config.json"
            for raw in ('{"n": 1, "n": 2}', '{"n": Infinity}', "[1,3]", "bad", " " * 32):
                target.write_text(raw)
                with self.assertRaises(InvalidModel):
                    read_object(target, limit=24)
        with self.assertRaises(InvalidModel):
            ModelConfig.micro({}, context=16)
        with self.assertRaises(InvalidModel):
            BlockScale.parse({"quantization_config": {"quant_method": "unknown"}})


class ParametersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "weights"

    def test_tiles(self):
        receipt, values = export(self.path, base("qwen2"))
        self.assertGreater(len(receipt.shards), 1)
        budget = Storage(chunk_bytes=128, cache_bytes=180)
        with SafeWeights.open(self.path, storage=budget) as source:
            self.assertEqual(source.config, ModelConfig.load(self.path))
            self.assertEqual(len(source.shards), len(receipt.shards))
            self.assertFalse(source.metadata)
            self.assertEqual(source.stats().reads, 0)
            for name, matrix in values.items():
                tiles = list(source.tiles(name))
                actual = np.concatenate([t for _, t in tiles])
                np.testing.assert_array_equal(actual, matrix)
                self.assertTrue(all(not data.flags.writeable for _, data in tiles))
                if matrix.ndim == 1:
                    continue
                ids = [matrix.shape[0]-1, 1, 3, 0, 1]
                np.testing.assert_array_equal(source.gather(name, ids), matrix[ids])
                x = np.ones((4, matrix.shape[1]), dtype=np.float32)
                prefix = name.removesuffix(".weight")
                y = x @ matrix.T + values.get(prefix + ".bias", 0.)
                partial = source.linear(prefix, x, start=1, stop=4)
                np.testing.assert_allclose(partial, y[:, 1:4], rtol=1e-5, atol=1e-6)
            with self.assertRaises(ResourceLimit):
                source.get("lm_head.weight")
            key = "model.norm.weight"
            source.get(key)
            source.get(key)
            stats = source.audit()
            self.assertLessEqual(stats.largest_read, budget.chunk_bytes)
            self.assertLessEqual(stats.peak_bytes, budget.cache_bytes)
            self.assertGreater(stats.evictions, 0)
            self.assertGreater(stats.hits, 0)
            source.evict()
            self.assertFalse(source.stats().resident_bytes)
        with self.assertRaises(Closed):
            source.get(key)
        with self.assertRaises(ResourceLimit):
            SafeWeights.open(self.path, storage=Storage(chunk_bytes=8))

    def test_integrity(self):
        data = base(tie_word_embeddings=True)
        cfg = ModelConfig.from_dict(data)
        values = arrays(cfg)
        with ArrayWeights(cfg, values) as store:
            reference = store.get("model.norm.weight")
            values["model.norm.weight"].fill(0)
            self.assertFalse(np.all(reference == 0))
        values["lm_head.weight"] = values["model.embed_tokens.weight"] + .5
        for failure in ("alias", "missing", "shape", "extra"):
            test = values.copy()
            if failure != "alias":
                del test["lm_head.weight"]
            if failure == "missing":
                del test["model.norm.weight"]
            if failure == "shape":
                test["model.norm.weight"] = np.zeros(2, dtype=np.float32)
            if failure == "extra":
                test["unrecognized"] = np.zeros(2, dtype=np.float32)
            raw = {k: ("F32", a.shape, a.tobytes()) for k, a in test.items()}
            path = write_safetensors(self.path, raw)
            with self.assertRaises(InvalidModel):
                SafeWeights.open(path, config=data)
        with SafeWeights.open(path, config=data, storage=Storage(strict=False)) as store:
            self.assertEqual(store.manifest.unused, ("unrecognized",))
        with self.assertRaises(InvalidModel):
            ArrayWeights(cfg, values)

    def test_fp8_block(self):
        data = base(quantization_config={"quant_method": "fp8", "weight_block_size": [5, 3]})
        cfg = ModelConfig.from_dict(data)
        weights = arrays(cfg)
        raw = {k: ("F32", a.shape, a.tobytes()) for k, a in weights.items()}
        name = "lm_head.weight"
        tensor = weights[name]
        encoded = pack_f8_e4m3(tensor.ravel().tolist())
        decoded = np.asarray(unpack_f8_e4m3(encoded), dtype=np.float32).reshape(tensor.shape)
        raw[name] = ("F8_E4M3", tensor.shape, encoded)
        scales = np.arange(1, 21, dtype="<f4").reshape(5, 4) / 3
        raw[name + "_scale_inv"] = ("F32", scales.shape, scales.tobytes())
        write_safetensors(self.path, raw)
        with SafeWeights.open(self.path, config=data, storage=Storage(chunk_bytes=160)) as source:
            reference = decoded * scales.repeat(5, axis=0).repeat(3, axis=1)[:23]
            value = np.concatenate([a for _, a in source.tiles(name, 2, 21)])
            np.testing.assert_array_equal(reference[2:21], value)
            self.assertEqual(source.manifest.scaled, (name,))
        raw[name + "_scale_inv"] = ("F32", scales.shape, (-scales).tobytes())
        write_safetensors(self.path, raw)
        with SafeWeights.open(self.path, config=data, storage=Storage(chunk_bytes=160)) as source:
            with self.assertRaises(InvalidModel):
                source.audit(scan=True)


class ExpertTests(unittest.TestCase):
    def test_corrected_gate(self):
        spec = ModelConfig.from_dict(base("deepseek_v3", routed_scaling_factor=2.5)).mixture
        raw = np.array([[9., 3., 0., 1.], [1., -5., 3., 2.]], np.float32)
        adjust = np.array([-10., -10., 0., 0.], np.float32)
        selected = route(raw, spec, correction=adjust)
        self.assertEqual(selected.indices.tolist(), [[3, 2], [2, 3]])
        original = 1 / (1 + np.exp(-raw))
        for i, indices in enumerate(selected.indices):
            reference = original[i, indices]
            np.testing.assert_allclose(selected.weights[i], reference / reference.sum() * 2.5, rtol=2e-7)
        selected.audit()
        self.assertEqual(selected.active_experts, 2)
        hidden = np.ones((2, 3), np.float32)
        out, stats = GroupedExperts(spec, chunk=1).execute(
            hidden, raw, lambda index, x: x * index, correction=adjust)
        expected = np.sum(selected.indices * selected.weights, axis=1)
        np.testing.assert_allclose(out, expected[:, None] * hidden, rtol=2e-7)
        self.assertEqual(stats.calls, 4)
        self.assertEqual(stats.counts, (0, 0, 2, 2))
        with self.assertRaises(InvalidRequest):
            route(raw, spec)

    def test_group_limited(self):
        spec = ModelConfig.from_dict(base("deepseek", topk_method="group_limited_greedy",
                                          norm_topk_prob=False)).mixture
        logits = np.array([[2., -1., 1., 1.], [0., 0., 0., 0.]], np.float32)
        chosen = route(logits, spec)
        self.assertEqual(chosen.indices.tolist(), [[0, 1], [0, 1]])
        scores = gate_scores(logits, "softmax")
        np.testing.assert_allclose(chosen.weights, scores[:, :2])
        self.assertLess(chosen.weights[1].sum(), 1.)
        with self.assertRaises(ResourceLimit):
            route(logits, spec, score_limit=1)

    def test_layers(self):
        x = np.array([0., -1., 2., 20.], np.float32)
        self.assertEqual(activation(x, "relu").tolist(), [0., 0., 2., 20.])
        np.testing.assert_allclose(activation(x, "silu"), x / (1 + np.exp(-x)), rtol=2e-7)
        target = np.array([.5 * v * (1 + math.erf(v / math.sqrt(2))) for v in x])
        np.testing.assert_allclose(activation(x, "gelu"), target, atol=1e-6)
        np.testing.assert_allclose(activation(x, "gelu_new"), target, atol=5e-4)
        values = np.full((3, 4), 1e35, dtype=np.float32)
        np.testing.assert_allclose(rms_norm(values, np.ones(4, np.float32), 1e-6), 1.)


class DecoderTest(unittest.TestCase):
    def test_micro(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "micro.safetensors"
            make_deterministic_micro_llama_safetensors(path, layers=2, d_model=16, n_heads=4,
                                                       n_kv_heads=2, d_ff=23, vocab_size=25)
            ids = (1, 7, 12, 9, 17, 9, 3, 22, 11)
            with open_weights(path) as root:
                reference = untiled(root.arrays(), ids, 4, 1.e-5)
            with Decoder.open(path, micro_context=24, options=ModelOptions(page_size=3)) as model:
                for chunk in (1, 4, 8):
                    np.testing.assert_allclose(model.logits(ids, chunk=chunk), reference,
                                               atol=7.e-7, rtol=1.e-5)
                self.assertEqual(model.processed, 27)
                self.assertEqual(model.projected, 27)
                self.assertEqual(len(model.last_stats), 2)
            with self.assertRaises(Closed):
                model.logits(ids)

    def test_architecture_paths(self):
        ids = [0, 3, 1, 2, 2, 4, 5, 3]
        opts = ModelOptions(page_size=3, attention_splits=3, expert_chunk=2)
        for family in ("llama", "qwen2", "qwen2_moe", "deepseek", "deepseek_v2", "deepseek_v3"):
            config = ModelConfig.from_dict(base(family))
            params = arrays(config)
            with self.subTest(family=family), Decoder.from_arrays(config, params, options=opts) as model:
                result = model.logits(ids)
                np.testing.assert_allclose(model.logits(ids, chunk=1), result, atol=2e-6, rtol=1e-5)
                layers = []
                list(model.chunks(ids, chunk=11, observe=lambda i, x, st: layers.append(i)))
                self.assertEqual(layers, [0, 1])
                if config.mixture:
                    self.assertEqual(model.last_stats[1].experts.assignments, 16)
                else:
                    reference = untiled(params, ids, config.heads, config.epsilon)
                    np.testing.assert_allclose(reference, result, atol=2e-6, rtol=1e-5)

    def test_storage(self):
        with TemporaryDirectory() as temp:
            ids = [1, 4, 3, 8, 4, 16, 1]
            for precision in ("BF16", "F16", "F32"):
                path = Path(temp) / precision
                export(path, base(), precision=precision)
                with open_weights(path) as store:
                    target = untiled(store.arrays(), ids, 3, 1e-5)
                with Decoder.open(path, storage=Storage(chunk_bytes=192, cache_bytes=256)) as model:
                    np.testing.assert_allclose(model.logits(ids, chunk=3), target, rtol=1.e-5, atol=1.e-6)
                    self.assertGreater(model.weights.stats().evictions, 0)

    def test_sliding_score(self):
        config = ModelConfig.from_dict(base(max_position_embeddings=6))
        docs = [[2, 4, 5, 6, 7, 8, 12, 14, 12, 9, 4, 5], [1, 7, 14]]
        with Decoder.from_arrays(config, arrays(config)) as model:
            rows = list(score_tokens(model, docs[0], stride=1, top=2))
            self.assertEqual([s.position for s in rows], list(range(1, len(docs[0]))))
            for i, score in enumerate(rows, 1):
                start = max(0, i - 6)
                self.assertEqual(score.context, i - start)
                value = model.logits(docs[0][start:i])[-1]
                self.assertEqual(score.alternatives[0].token, int(np.argmax(value)))
                target = value[docs[0][i]] - math.log(sum(math.exp(z) for z in value))
                self.assertAlmostEqual(score.logprob, float(target), places=5)
            by_doc = Accumulator()
            for doc in docs:
                by_doc.merge(Accumulator().extend(score_tokens(model, doc)).summary())
            stats = perplexity(model, docs)
            self.assertAlmostEqual(stats.perplexity, by_doc.summary().perplexity)
            self.assertEqual(stats.count, 13)
            self.assertTrue(json.dumps(stats.as_record(), allow_nan=False))
            self.assertEqual(perplexity(model, docs, bos=0).count, 15)
            self.assertEqual(measure(np.zeros(5), 3, 2).rank, 4)

    def test_shared_ranking(self):
        config = ModelConfig.from_dict(base())
        with Decoder.from_arrays(config, arrays(config), options=ModelOptions(page_size=4)) as model:
            prefix = [1, 2, 3, 4, 5, 7]
            seqs = [[1], [4, 9, 3, 7], [4, 9, 3, 7], [1, 8, 3, 4, 5, 6, 7, 8, 5]]
            results = rank(model, prefix, seqs, length_penalty=1, chunk=2)
            self.assertEqual(results.copied_pages, 3)
            self.assertEqual(results.forwarded, len(prefix) + sum(len(s) - 1 for s in seqs))
            self.assertEqual(results.best, results.items[0])
            self.assertEqual(results.items[0].score, max(r.score for r in results.items))
            for result in results.items:
                scores = score_tokens(model, prefix + list(result.ids), prefix=len(prefix))
                target = Accumulator().extend(scores).summary()
                self.assertAlmostEqual(result.score, -target.cross_entropy, places=5)
