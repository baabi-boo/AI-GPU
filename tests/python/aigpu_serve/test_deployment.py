# SPDX-License-Identifier: Apache-2.0
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_serve import (Filters, InvalidModel, InvalidRequest, Limits, ModelOptions, Request,
                         ResourceLimit, Sampling, Storage)
from aigpu_serve.deployment import (CacheOptions, Deployment, DraftOptions, LocalCheckpoint,
                                    NativeDevice, TextOptions)
from aigpu_serve.dispatch import DispatchLimits
from aigpu_serve.protocol import encode_json
from model_fixture import base, export


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name) / "export"

    def model(self, **opts):
        export(self.folder, base(vocab_size=259, max_position_embeddings=96), max_shard_bytes=16384)
        return LocalCheckpoint(self.folder, **opts)

    def test_inventory(self):
        target = self.model(storage=Storage(cache_bytes=800))
        info = target.inspect()
        self.assertEqual(info["weight_reads"]["reads"], 0)
        self.assertGreater(info["shards"], 1)
        self.assertEqual(info["max_context_pages"], 6)
        self.assertEqual(info["max_context_bytes"], 96 * 2 * 8 * 4)
        full = target.inspect(scan=True, inventory=True)
        self.assertEqual(json.loads(encode_json(full))["weights"][0]["shape"], [259, 12])
        self.assertGreater(full["weight_reads"]["reads"], 0)
        self.assertLessEqual(full["weight_reads"]["peak_bytes"], 800)
        self.assertEqual(info["manifest"], full["manifest"])
        self.assertGreater(len(full["weights"]), 10)
        self.assertNotIn("weights", info)
        with target.open() as model:
            actual = model.logits([1, 4, 3])
            self.assertEqual(actual.shape, (3, 259))
        self.assertTrue(model.weights.closed)

    def test_native_preview(self):
        target = self.model()
        data = self.folder / "config.json"
        # An inspection must not dlopen or run these files.
        native = NativeDevice(data, data)
        candidate = replace(target, device=native)
        self.assertEqual(candidate.inspect()["requested_backend"], "native-attention")
        with self.assertRaises(InvalidModel):
            NativeDevice(data, self.folder)
        with self.assertRaises(InvalidRequest):
            DraftOptions(candidate)

    def test_latent(self):
        export(self.folder, base("deepseek_v3"))
        target = LocalCheckpoint(self.folder, options=ModelOptions(latent_cache=True))
        info = target.inspect()
        self.assertEqual(info["max_context_bytes"], info["latent_comparison"]["latent_bytes"])
        self.assertGreater(info["latent_comparison"]["saved_bytes"], 0)
        with Deployment(target).engine() as worker:
            self.assertEqual(worker.model.geometry.heads, 1)

    def test_sizing(self):
        target = self.model(options=ModelOptions(context=49))
        cache = CacheOptions(byte_limit=10344, guard_bytes=100, prefix_pages=3)
        app = Deployment(target, cache=cache)
        with target.weights() as source:
            capacity = app.capacity(source.config)
            self.assertEqual(capacity.pages, 10)
            self.assertEqual(capacity.slack_bytes, 4)
            self.assertEqual(capacity.max_sequences, 2)
            for alt in (dict(pages=11), dict(pages=3), dict(byte_limit=100),
                        dict(byte_limit=1000), dict(prefix_pages=11)):
                with self.assertRaises(ResourceLimit):
                    replace(app, cache=replace(cache, **alt)).capacity(source.config)
        with app.engine() as engine:
            self.assertEqual(engine.cache.pool.total, 10)
            self.assertEqual(engine.context, 49)
        self.assertTrue(engine.closed)

    def test_deployment(self):
        target = self.model()
        app = Deployment(target, name="local-test", dispatch=DispatchLimits(group_size=2),
                         text=TextOptions(byte_offset=3, template="plain", system="System text"),
                         cache=CacheOptions(prefix_pages=16), audit=True)
        info = app.describe()
        self.assertEqual(info["chat_template"], "plain")
        self.assertEqual(info["limits"]["choices"], 2)
        self.assertEqual(info["cache"]["pages"], 16 * 6 + 16)
        self.assertNotIn(b"System text", encode_json(info))
        body = dict(model=app.name, max_tokens=5, messages=[{"role": "user", "content": "yes?"}],
                    guided_choice=["yes"])
        with app.serve() as service:
            result = service.complete(body, chat=True)
            self.assertEqual(result["choices"][0]["message"]["content"], "yes")
            second = service.complete(body, chat=True)
            self.assertGreater(second["usage"]["prompt_tokens_details"]["cached_tokens"], 0)
            with self.assertRaises(InvalidRequest):
                service.complete(dict(body, n=3), chat=True)
        self.assertTrue(service.dispatcher.closed)

    def test_distilled_draft(self):
        target = self.model()
        limits = Limits(speculation=4)
        app = Deployment(target, scheduler=limits, draft=DraftOptions(target, prefix_pages=4),
                         text=TextOptions(byte_offset=3))
        spec = app.describe()["draft"]
        self.assertEqual(spec["cache"]["pages"], 6 + 4 + 1)
        self.assertEqual(spec["distribution_bytes"], 4 * 259 * 16)
        request = Request("one", (1, 4), Sampling(max_tokens=12, filters=Filters(temperature=0)))
        with app.engine() as engine:
            result, = engine.generate([request])
            result.require_success()
            self.assertEqual(result.usage.accepted, result.usage.proposed)
            self.assertGreater(result.usage.accepted, 6)
            draft = engine.drafter.forward
            self.assertGreater(draft.stats().active_tokens, 0)
        self.assertTrue(draft.model.weights.closed)
        with self.assertRaises(ResourceLimit):
            replace(app, draft=DraftOptions(target, cache_bytes=10)).describe()
        with self.assertRaises(ResourceLimit):
            replace(app, scheduler=Limits(logit_bytes=128, speculation=4)).describe()
        with self.assertRaises(ResourceLimit):
            with replace(app, draft=DraftOptions(target, distribution_bytes=20)).engine():
                self.fail("draft should not open")

    def test_validation(self):
        target = self.model()
        with self.assertRaises(InvalidModel):
            LocalCheckpoint(self.folder / "missing")
        for method in (lambda: TextOptions(byte_offset=3, tokenizer=self.folder),
                       lambda: TextOptions(system="no chat"), lambda: TextOptions(template="unknown"),
                       lambda: Deployment(target, draft=DraftOptions(target)),
                       lambda: Deployment(target, scheduler=Limits(token_budget=8192)),
                       lambda: replace(target, options=ModelOptions(context=200)).inspect()):
            with self.assertRaises(InvalidRequest):
                method()
        with self.assertRaises(InvalidModel):
            Deployment(target, text=TextOptions(byte_offset=0)).describe()
