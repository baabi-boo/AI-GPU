# SPDX-License-Identifier: Apache-2.0
"""Independent checks of head absorption, sharing and paged MLA."""

import ctypes
from dataclasses import replace
import unittest

import numpy as np

from aigpu_serve import (Cache, Decoder, Filters, InvalidRequest, ModelConfig, ModelOptions,
                         Policy, Request, ResourceLimit, Sampling, StateError, Storage, attend)
from aigpu_serve.batch import Batch, Work
from aigpu_serve.latent import LatentCost, LatentPaged, LatentStorage, Projection, absorbed_view
from aigpu_serve.layers import Paged
from aigpu_serve.native_attention import NativePlan
from aigpu_serve.native_latent import LatentPlan
from model_fixture import arrays, base


class Compressed(unittest.TestCase):
    def test_combined_width(self):
        cfg = ModelConfig.from_dict(base("deepseek_v2", kv_lora_rank=65532))
        self.assertEqual(cfg.geometry(latent_cache=True).key_width, 65532)
        large = ModelConfig.from_dict(base("deepseek_v2", kv_lora_rank=65533))
        self.assertEqual(large.geometry().key_width, 7)
        with self.assertRaises(InvalidRequest):
            large.geometry(latent_cache=True)

    def test_compare(self):
        ids = (1, 2, 4, 6, 3, 10, 18, 6, 5, 1, 4, 21)
        for family in ("deepseek_v2", "deepseek_v3"):
            for rank in (2, 7, 13):
                with self.subTest(family=family, rank=rank):
                    cfg = ModelConfig.from_dict(base(family, kv_lora_rank=rank, attention_bias=True,
                                                     rope_interleave=rank != 7,
                                                     q_lora_rank=8 if rank == 2 else None,
                                                     attn_logit_softcapping=1.4,
                                                     use_sliding_window=True, sliding_window=4))
                    state = arrays(cfg)
                    with Decoder.from_arrays(cfg, state) as ref:
                        expected = ref.logits(ids)
                    options = ModelOptions(page_size=3, latent_cache=True)
                    backend = LatentPaged(query_tile=3, split=5, head_tile=2)
                    with Decoder.from_arrays(cfg, state, options=options, attention=backend,
                                             storage=Storage(chunk_bytes=128)) as model:
                        for n in (1, 4, 12):
                            computed = model.logits(ids, chunk=n)
                            np.testing.assert_allclose(computed, expected, atol=3e-6, rtol=3e-5)
                        report = model.last_stats[0].attention["score"]
                        self.assertIsInstance(report, LatentCost)
                        self.assertEqual(report.transformed_queries, len(ids) * cfg.heads)
                        self.assertEqual(report.projection_macs, len(ids) * cfg.heads * (3 + 2) * rank)
                        self.assertEqual(report.projection_tiles, 2)
                        self.assertEqual(report.attention.visible_pairs, (1 + 2 + 3 + 9*4) * 3)
                        self.assertLessEqual(model.weights.stats().largest_read, 128)

    def test_prefix_and_formats(self):
        cfg = ModelConfig.from_dict(base("deepseek_v3"))
        state = arrays(cfg)
        sampling = Sampling(max_tokens=5, filters=Filters(temperature=0))
        ids = (3, 5, 1, 14, 7, 9, 4)
        for fmt in ("f32", "f16", "bf16", "i8"):
            options = ModelOptions(page_size=3, latent_cache=True, cache_dtype=fmt)
            with Decoder.from_arrays(cfg, state, options=options) as model:
                expected = model.logits(ids)
                np.testing.assert_allclose(model.logits(ids, chunk=2), expected, atol=3e-6, rtol=3e-5)
                with model.engine(pages=14, prefix_pages=3, audit=True) as engine:
                    pair = [Request("one", ids, sampling), Request("two", ids[::-1], sampling)]
                    a, b = engine.generate(pair)
                    a.require_success()
                    b.require_success()
                    again, = engine.generate([pair[1]])
                    self.assertEqual(again.require_success().tokens, b.tokens)
                    self.assertGreater(again.usage.cached_tokens, 0)
                saved = LatentStorage.measure(cfg, len(ids), page_size=3, dtype=fmt)
                self.assertEqual(saved.compressed, 3 * model.geometry.page_bytes)
                self.assertEqual(saved.saved, saved.expanded - saved.compressed)
                self.assertEqual(saved.as_record()["latent_bytes"], saved.compressed)
                self.assertLess(saved.fraction, 1)

    def test_bad_combinations(self):
        cfg = ModelConfig.from_dict(base("deepseek_v2"))
        weights = arrays(cfg)
        enabled = ModelOptions(latent_cache=True)
        regular = ModelConfig.from_dict(base("qwen2"))
        with self.assertRaises(InvalidRequest):
            Decoder.from_arrays(regular, arrays(regular), options=enabled)
        with self.assertRaises(InvalidRequest):
            Decoder.from_arrays(cfg, weights, options=enabled, attention=Paged())
        with self.assertRaises(InvalidRequest):
            Decoder.from_arrays(cfg, weights, attention=LatentPaged())
        with self.assertRaises(InvalidRequest):
            ModelOptions(latent_cache=1)
        for backend in (LatentPaged(output_bytes=118), LatentPaged(score_limit=3)):
            with Decoder.from_arrays(cfg, weights, options=enabled, attention=backend) as model:
                with self.assertRaises(ResourceLimit):
                    model.logits([1, 2, 3, 4])
                self.assertEqual(model.calls, 0)

    def test_mla_borrowed_views(self):
        cfg = ModelConfig.from_dict(base("deepseek_v3"))
        geometry = cfg.geometry(page_size=2, dtype="f32", latent_cache=True)
        rng = np.random.default_rng(83)
        with Cache(geometry, 8, vocab=cfg.vocab, context=cfg.context) as cache:
            cache.create("main")
            low = rng.uniform(size=(5, 1, 6)).astype("f4")
            pos = rng.normal(size=(5, 1, 4)).astype("f4")
            with cache.begin({"main": [9, 8, 7, 6, 5]}) as append:
                append.write_batch(0, low, pos)
                append.write_batch(1, low, -pos)
            source = absorbed_view(cache.view("main"), 0)
            original = source.materialize(0)
            np.testing.assert_array_equal(original.keys, np.concatenate((low, pos), axis=-1))
            np.testing.assert_array_equal(original.values, low)
            cache.fork("main", "branch", length=3)
            with cache.begin({"branch": [1, 2]}) as append:
                append.write_batch(0, -low[3:], pos[3:])
                append.write_batch(1, -low[3:], -pos[3:])
            np.testing.assert_array_equal(source.materialize(0).values, low)
            cache.release("main")
            with self.assertRaises(StateError):
                source.table(0)

    def test_bias_and_multiple_packed_spans(self):
        cfg = ModelConfig.from_dict(base("deepseek_v2"))
        state = arrays(cfg)
        enabled = ModelOptions(page_size=4, latent_cache=True)
        rng = np.random.default_rng(775)
        with Decoder.from_arrays(cfg, state, options=enabled) as model, \
             Cache(model.geometry, 10, vocab=cfg.vocab, context=cfg.context) as cache:
            projection = Projection(model.weights, 0)
            self.assertEqual(projection.matrix().nbytes, projection.size)
            with self.assertRaises(ResourceLimit):
                projection.matrix(byte_limit=projection.size - 1)
            weights = state[projection.name].reshape(3, 5, 6)
            inputs = {"first": (3, 2), "second": (1, 2, 3, 4, 5, 6)}
            for key in inputs:
                cache.create(key)
            with cache.begin(inputs) as tx:
                batch = Batch(tx, [Work(k, v, True, True) for k, v in inputs.items()])
                q = rng.normal(size=(8, 3, 7)).astype("f4")
                low = rng.normal(size=(8, 1, 6)).astype("f4")
                pe = rng.normal(size=(8, 1, 4)).astype("f4")
                tx.write_batch(0, low, pe)
                tx.write_batch(1, low, pe)
                backend = LatentPaged(head_tile=1, split=2)
                policy = Policy(slopes=(.1,.3,.4), window=3, sink=1, softcap=2.)
                result, cost = backend.apply_latent(q, batch, projection, policy)
                self.assertEqual(set(cost), set(inputs))
                full = cfg.geometry(page_size=4, dtype="f32")
                with Cache(full, 10, vocab=cfg.vocab, context=cfg.context) as expanded:
                    for key in inputs:
                        expanded.create(key)
                    with expanded.begin(inputs) as other:
                        kv = np.einsum("tr,hwr->thw", low[:, 0], weights)
                        k = np.concatenate((kv[:, :, :3], np.repeat(pe, 3, axis=1)), axis=-1)
                        v = kv[:, :, 3:]
                        other.write_batch(0, k, v)
                        other.write_batch(1, k, v)
                        for span in batch.spans:
                            row = span.token_slice
                            expected = attend(q[row], other.view(span.work.name), 0, policy=policy)
                            np.testing.assert_allclose(result[row], expected.output, atol=2e-6, rtol=2e-5)

    def test_native_sizes(self):
        base_plan = NativePlan(3, 8, 6, 1, 7, 4, 9, 4, 3, 2, 3, .5, 0.)
        plan = LatentPlan(base_plan, 5, 11, 3)
        self.assertEqual(plan.query_shape, (3, 6, 9))
        self.assertEqual(plan.output_shape, (3, 6, 11))
        self.assertEqual(plan.projection_shape, (3, 16, 7))
        self.assertEqual(plan.elements, (162, 84, 48, 336, 198))
        self.assertEqual(plan.transfer_bytes, 4*(162+84+48+336+198+3))
        self.assertEqual(plan.abi().content, 5)
        self.assertEqual(plan.abi().rank, 7)
        self.assertEqual(ctypes.sizeof(plan.abi()), 60)
        for wrong in (dict(content=0), dict(values=False), dict(groups=4),
                      dict(storage=replace(base_plan, kv_heads=2))):
            with self.assertRaises(InvalidRequest):
                replace(plan, **wrong)
