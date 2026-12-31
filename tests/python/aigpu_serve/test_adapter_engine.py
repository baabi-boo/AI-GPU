# SPDX-License-Identifier: Apache-2.0

from contextlib import contextmanager
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_serve import (ArrayWeights, Closed, Collector, Conflict, Decoder, Filters, InvalidModel,
                         InvalidRequest, Limits, ModelConfig, ModelOptions, NotFound, NumericalError,
                         Request, ResourceLimit, Sampling)
from aigpu_serve.adapters import (Adapter, AdapterBank, AdapterLimits, Blend, Factors, Reference,
                                  Selection)
from aigpu_serve.adapters.projection import RoutedWeights, RowPlan, WorkStats
from aigpu_serve.dispatch import Dispatcher
from aigpu_serve.speculative import ModelDraft

from adapter_fixture import make_adapter, merged
from model_fixture import arrays, base


def request(name, selection=None, ids=(3, 7, 5, 1, 2), count=4, **kwargs):
    policy = Sampling(max_tokens=count, filters=Filters(temperature=0.), top_logprobs=3)
    return Request(name, ids, policy, adapter=selection, **kwargs)


def solo(config, values, options, terms, req):
    expected = merged(values, terms)
    if config.tied:
        config = replace(config, tied=False)
    with Decoder.from_arrays(config, expected, options=options) as model:
        with model.engine(pages=32) as engine:
            answer, = engine.generate([replace(req, adapter=None)])
            return answer.require_success()


class Integrated(unittest.TestCase):
    def setUp(self):
        self.config = ModelConfig.from_dict(base())
        self.values = arrays(self.config)
        self.opts = ModelOptions(page_size=2)
        self.model = Decoder.from_arrays(self.config, self.values, options=self.opts)
        self.addCleanup(self.model.close)
        self.bank = AdapterBank(self.config)
        self.addCleanup(self.bank.close)
        self.left = make_adapter(self.config)
        self.right = make_adapter(self.config, seed=59, rank=3)
        self.x = self.bank.publish("a", self.left)
        self.y = self.bank.publish("b", self.right)

    def _engine(self, **kwargs):
        engine = self.model.engine(pages=32, prefix_pages=12, adapters=self.bank, audit=True, **kwargs)
        self.addCleanup(engine.close)
        return engine

    def _compare(self, result, answer):
        self.assertEqual(result.require_success().tokens, answer.tokens)
        self.assertEqual(result.finish, answer.finish)
        for actual, expected in zip(result.choices, answer.choices, strict=True):
            self.assertAlmostEqual(actual.logprob, expected.logprob, delta=6e-6)
            self.assertEqual([t.token for t in actual.alternatives],
                             [t.token for t in expected.alternatives])

    def test_replacement_in_flight(self):
        engine = self._engine(limits=Limits(max_sequences=1, prefill_chunk=2))
        stale = Selection((self.x.reference(),))
        first = request("live", "a")
        queued = request("queued", stale, count=2)
        new = request("replacement", "a")
        engine.submit_many((first, queued))
        self.assertEqual(engine.step(), ())
        self.assertEqual(engine.inspect("queued").phase, "waiting")
        current = self.bank.publish("a", self.right, expected=self.x.version)
        self.assertEqual(engine.adapter_revisions("live"), (self.x,))
        self.assertEqual(engine.adapter_revisions("queued"), (self.x,))
        self.assertEqual(self.bank.snapshot().retired_bytes, self.left.nbytes)
        with self.assertRaises(Conflict):
            engine.submit(request("stale", stale))
        engine.submit(new)
        self.assertEqual(engine.adapter_revisions("replacement"), (current,))
        events = Collector()
        events.extend(engine.stream())
        for req, adapter in ((first, self.left), (queued, self.left), (new, self.right)):
            self._compare(events.results[req.name], solo(self.config, self.values, self.opts,
                                                        [(adapter, 1)], req))
        self.assertEqual(events.results["queued"].usage.cached_tokens, 4)
        self.assertEqual(events.results["replacement"].usage.cached_tokens, 0)
        stats = engine.snapshot()
        self.assertEqual(stats["adapters"]["bank"]["retired"], 0)
        self.assertEqual(stats["adapters"]["bank"]["references"], 0)
        self.assertNotIn("replacement", json.dumps(stats))

    def test_namespace_isolation(self):
        engine = self._engine()
        original = request("x", "a", namespace="domain")
        engine.submit(original)
        engine.step()
        scope = engine.cache.namespace("x")
        engine.cancel("x")
        for adapter, tenant, expect in (("a", "domain", 4), ("a", "domain2", 0),
                                        ("b", "domain", 0), (None, scope, 0),
                                        (Selection.one("a", coefficient=-1), "domain", 0)):
            req = request("x", adapter, namespace=tenant)
            answer, = engine.generate([req])
            self.assertEqual(answer.require_success().usage.cached_tokens, expect)
        self.bank.publish("a", self.left, expected=self.x.version)
        answer, = engine.generate([original])
        self.assertEqual(answer.require_success().usage.cached_tokens, 0)
        self.assertEqual(self.bank.snapshot().leased, 0)

    def test_group_rejection_and_retry(self):
        engine = self._engine()
        jobs = [request("r", "a"), request("s", "b")]
        with self.assertRaises(NotFound):
            engine.submit_many([*jobs, request("missing", "none")])
        self.assertEqual(self.bank.snapshot().leased, 0)
        self.assertEqual(engine.pending, 0)
        original = engine.scheduler.submit

        def submit(name, *args, **kwargs):
            if name == "s":
                raise ResourceLimit("injected")
            return original(name, *args, **kwargs)

        with patch.object(engine.scheduler, "submit", side_effect=submit):
            with self.assertRaises(ResourceLimit):
                engine.submit_many(jobs)
        self.assertEqual(engine.pending, 0)
        self.assertEqual(self.bank.snapshot().references, 0)
        engine.audit()
        actual = engine.generate(jobs)
        for req, result, factors in zip(jobs, actual, (self.left, self.right), strict=True):
            self._compare(result, solo(self.config, self.values, self.opts, [(factors, 1)], req))

    def test_timeout_cancel_and_shutdown(self):
        now = [0.]
        engine = self._engine(clock=lambda: now[0], limits=Limits(max_sequences=1))
        engine.submit_many([request("late", "a", timeout=.02), request("cancel", "a"),
                            request("stop", "b")])
        engine.step()
        engine.cancel("cancel")
        now[0] += 1
        results = engine.step()
        self.assertIn(("late", "timeout"), [(x.name, x.finish) for x in results])
        self.assertEqual(self.bank.snapshot().leased, 1)
        engine.close()
        self.assertEqual(self.bank.snapshot().leased, 0)
        self.assertEqual(self.bank.get("a"), self.x)

    def test_close_while_pinned(self):
        engine = self._engine()
        req = request("live", "a")
        engine.submit(req)
        self.bank.close()
        self.assertEqual(self.bank.snapshot().retired, 1)
        with self.assertRaises(Closed):
            engine.submit(request("too-late", "a"))
        batch = Collector()
        batch.extend(engine.stream())
        self._compare(batch.results[req.name], solo(self.config, self.values, self.opts,
                                                   [(self.left, 1.)], req))
        self.assertEqual(self.bank.snapshot().resident_bytes, 0)
        answer, = engine.generate([request("plain")])
        answer.require_success()

    def test_isolated_failure_in_output_layer(self):
        bad = Factors(np.full((2, 12), 1e35), np.full((23, 2), 1e20), 2)
        self.bank.publish("bad", Adapter(self.config, {"lm_head": bad}))
        engine = self._engine()
        jobs = [request("left", "a"), request("bad", "bad"), request("base")]
        left, failed, plain = engine.generate(jobs)
        self._compare(left, solo(self.config, self.values, self.opts, [(self.left, 1)], jobs[0]))
        self._compare(plain, solo(self.config, self.values, self.opts, [], jobs[2]))
        self.assertIsInstance(failed.error, NumericalError)
        self.assertGreater(engine.cache.stats().rollbacks, 0)
        self.assertGreater(engine.snapshot()["counters"]["split_retries"], 0)
        self.assertEqual(self.bank.snapshot().references, 0)
        engine.audit()

    def test_rejection_without_capability(self):
        with self.model.engine(pages=16) as engine:
            with self.assertRaises(InvalidRequest):
                engine.submit(request("a", "a"))
            self.assertEqual(engine.pending, 0)
            engine.submit(request("b"))
            self.assertEqual(engine.adapter_revisions("b"), ())
        with self.assertRaises(InvalidRequest):
            request("bad", [])
        with self.assertRaises(InvalidModel):
            self.model.engine(pages=12, adapters=AdapterBank(replace(self.config, context=12)))
        with self.assertRaises(InvalidRequest):
            self.model.engine(pages=12, adapters="wrong")
        with self.assertRaises(NotFound):
            self._engine().adapter_revisions("missing")

    def test_speculative_rows_and_discard(self):
        def proposals(ids):
            return np.arange(self.config.vocab, dtype=np.float32)

        engine = self._engine(limits=Limits(speculation=3, token_budget=8),
                              drafter=ModelDraft(proposals))
        jobs = [request("a", "a", count=9), request("b", "b", count=7)]
        results = engine.generate(jobs)
        for req, result, adapter in zip(jobs, results, (self.left, self.right), strict=True):
            self._compare(result, solo(self.config, self.values, self.opts, [(adapter, 1)], req))
        stats = engine.snapshot()
        self.assertGreater(stats["adapters"]["work"]["logit_rows"], 16)
        self.assertEqual(self.bank.snapshot().leased, 0)

    def test_dispatcher_cancel_and_release(self):
        @contextmanager
        def factory():
            with Decoder.from_arrays(self.config, self.values, options=self.opts) as model:
                with model.engine(pages=32, adapters=self.bank, audit=True) as engine:
                    yield engine

        with Dispatcher(factory) as owner:
            expected = request("normal", "b")
            result, = owner.generate([expected])
            self._compare(result, solo(self.config, self.values, self.opts, [(self.right, 1)], expected))
            with owner.submit(request("long", "a", count=18)) as stream:
                next(stream)
                stream.cancel()
            self.assertTrue(owner.wait_idle(timeout=10))
            self.assertEqual(self.bank.snapshot().references, 0)
            with self.assertRaises(NotFound):
                owner.generate([request("unknown", "c")])

    def test_blend_and_ragged_experts(self):
        selected = Selection((Reference("a", .75), Reference("b", -.35)))
        limits = Limits(prefill_chunk=3, token_budget=6, max_sequences=4)
        for family, tied, latent in (("llama", True, False), ("qwen2", False, False),
                                     ("qwen2_moe", False, False), ("deepseek_v2", False, False),
                                     ("deepseek_v2", False, True), ("deepseek_v3", False, True)):
            with self.subTest(family=family, latent=latent):
                config = ModelConfig.from_dict(base(family, tie_word_embeddings=tied))
                values = arrays(config)
                opts = ModelOptions(page_size=3, expert_chunk=1, latent_cache=latent)
                a = make_adapter(config, rank=None, seed=1)
                b = make_adapter(config, rank=2, seed=2, stabilized=True)
                with AdapterBank(config, limits=AdapterLimits(workspace=48)) as bank:
                    bank.publish("a", a)
                    bank.publish("b", b)
                    jobs = [request("a", "a"), request("mix", selected, ids=(2, 5)),
                            request("base", ids=(2, 6, 1, 17, 3, 7)), request("b", "b", ids=(2,))]
                    terms = [[(a, 1.)], [(a, .75), (b, -.35)], [], [(b, 1.)]]
                    with Decoder.from_arrays(config, values, options=opts) as model:
                        with model.engine(pages=32, adapters=bank, limits=limits, audit=True) as engine:
                            outputs = engine.generate(jobs)
                            work = engine.snapshot()["adapters"]["work"]
                            self.assertGreater(work["products"], 1)
                            self.assertLessEqual(work["workspace_peak"], 48)
                            self.assertTrue(work["embedding_rows"])
                            self.assertTrue(work["logit_rows"])
                            if config.mixture is not None:
                                self.assertTrue(work["expert_rows"])
                            if latent:
                                self.assertTrue(work["latent_slices"])
                for req, result, updates in zip(jobs, outputs, terms, strict=True):
                    self._compare(result, solo(config, values, opts, updates, req))

    def test_absorption_without_projection_update(self):
        config = ModelConfig.from_dict(base("deepseek_v2"))
        opts = ModelOptions(page_size=2, latent_cache=True)
        data = arrays(config)
        delta = make_adapter(config, targets=["model.layers.1.self_attn.o_proj"])
        req = request("one", "a")
        with AdapterBank(config) as bank:
            bank.publish("a", delta)
            with Decoder.from_arrays(config, data, options=opts) as model:
                with model.engine(pages=16, adapters=bank, audit=True) as engine:
                    result, = engine.generate([req])
                    self.assertEqual(engine.snapshot()["adapters"]["work"]["latent_slices"], 0)
        self._compare(result, solo(config, data, opts, [(delta, 1)], req))

    def test_workspace_rejected_for_projection(self):
        bank = AdapterBank(self.config, limits=AdapterLimits(workspace=8))
        bank.publish("a", self.left)
        with self.model.engine(pages=32, adapters=bank, audit=True) as engine:
            err, success = engine.generate([request("bad", "a"), request("good")])
            self.assertIsInstance(err.error, ResourceLimit)
            self._compare(success, solo(self.config, self.values, self.opts, [], request("good")))
        self.assertEqual(bank.snapshot().references, 0)

    def test_explicit_projection_permutation_and_vocab_slice(self):
        blend = Blend.single(self.right, coefficient=-.25)
        plan = RowPlan([(1, None), (2, blend), (3, None), (2, blend)])
        permutation = np.array([7, 1, 3, 6, 0, 2, 5, 7])
        data = np.random.default_rng(52).normal(size=(8, 12)).astype("f4")
        head = "lm_head.weight"
        expanded = merged(self.values, blend.terms)[head]
        with ArrayWeights(self.config, self.values) as source:
            stats = WorkStats()
            weights = RoutedWeights(source, plan, 16, stats)
            part = weights.for_rows(permutation)
            got = part.linear("lm_head", data[permutation], start=3, stop=11)
            for i, row in enumerate(permutation):
                want = self.values[head] if row in (0, 3, 4, 5) else expanded
                np.testing.assert_allclose(got[i], data[row] @ want[3:11].T, atol=5e-7)
            self.assertEqual(stats.workspace_peak, 16)
            self.assertEqual(stats.logit_rows, 5)
            self.assertEqual(stats.multiply_adds, 5 * (12 + 8) * 3)

    def test_sharded_expert_delegates_by_number(self):
        from aigpu_serve.parallel.experts import ParallelFeedForward
        from aigpu_serve.routing import route

        config = ModelConfig.from_dict(base("qwen2_moe"))
        hidden = np.arange(36, dtype="f4").reshape(3, 12)
        logits = np.eye(3, config.mixture.experts, dtype="f4")
        calls = []

        def gated(name, rows):
            calls.append((name, len(rows)))
            return rows

        with ArrayWeights(config, arrays(config)) as source:
            tensor = SimpleNamespace(weights=source, gated=gated)
            block = ParallelFeedForward(tensor, 1, expert_chunk=1, score_limit=32)
            plans = route(logits, config.mixture)
            actual, count = block._single(hidden, plans)
            self.assertEqual(count, len(calls))
            self.assertEqual(calls, [(f"model.layers.1.mlp.experts.{d.expert}", 1)
                                     for d in plans.dispatches(chunk=1)])
            np.testing.assert_allclose(actual, hidden * plans.weights.sum(axis=1)[:, None], rtol=2e-7)


if __name__ == "__main__":
    unittest.main()
