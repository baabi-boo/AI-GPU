# SPDX-License-Identifier: Apache-2.0
from dataclasses import replace
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_serve import (Closed, Conflict, Decoder, Filters, InvalidModel, InvalidRequest, Limits,
                         ModelConfig, ModelOptions, NumericalError, Request, ResourceLimit, Sampling)
from aigpu_serve.draft_cache import DraftCursor
from model_fixture import arrays, base


def make(seed=1, page=3, **kwargs):
    config = ModelConfig.from_dict(base(**kwargs))
    options = ModelOptions(page_size=page)
    return Decoder.from_arrays(config, arrays(config, seed), options=options)


class DraftTests(unittest.TestCase):
    def test_reuse_and_fork(self):
        with make() as draft, DraftCursor(draft, chunk=2, prefix_pages=12) as cursor:
            expected = 0
            for history, added in (
                ((1, 2, 3, 4), 4), ((1, 2, 3, 4, 5, 6), 2),
                ((1, 2, 3, 4, 5, 6), 0), ((1, 2, 3, 4, 7), 1),
                ((8, 9, 10, 11), 4), ((1, 2, 3, 4, 5, 6, 7), 1),
                ((1, 2, 3, 4), 1), ((1,), 1),
            ):
                out = cursor(history)
                expected += added
                self.assertEqual(cursor.stats().evaluated_tokens, expected)
                self.assertFalse(out.flags.writeable)
                np.testing.assert_allclose(out, draft.logits(history)[-1], atol=5e-7)
                cursor.cache.audit()
                self.assertEqual(cursor.cache.ids("draft"), history)
            self.assertEqual(cursor.stats().exact_hits, 1)
            self.assertEqual(cursor.stats().shared_tokens, 6)
            self.assertGreater(cursor.stats().rollbacks, 0)
            cursor.clear()
            self.assertFalse(cursor.cache.match((1, 2, 3, 4)))
            self.assertFalse(cursor.cache.ids("draft"))
        self.assertTrue(draft.weights.closed)
        cursor.close()
        with self.assertRaises(Closed):
            cursor((1,))

    def test_prediction_ownership(self):
        with make() as draft, DraftCursor(draft) as cursor:
            out = cursor([2, 1, 9])
            saved = out.copy()
            out.flags.writeable = True
            out[:] = 0
            np.testing.assert_array_equal(cursor([2, 1, 9]), saved)
            self.assertEqual(cursor.stats().exact_hits, 1)

    def test_retry(self):
        with make() as draft, DraftCursor(draft, chunk=2) as cursor:
            predict = draft.forward

            def fail_second(batch):
                value = predict(batch)
                if draft.calls == 2:
                    raise NumericalError("injected")
                return value

            with patch.object(draft, "forward", fail_second):
                with self.assertRaises(NumericalError):
                    cursor([1, 2, 3, 4])
                cursor.cache.audit()
                self.assertEqual(cursor.cache.ids("draft"), (1, 2))
                predicted = cursor([1, 2, 3, 4])
            self.assertEqual(cursor.stats().failures, 1)
            self.assertEqual(cursor.stats().evaluated_tokens, 4)
            np.testing.assert_allclose(predicted, draft.logits([1, 2, 3, 4])[-1], atol=3e-7)

    def test_budgets_and_lifecycle(self):
        with make() as model, make(vocab_size=27) as other, make(bos_token_id=6) as special:
            with self.assertRaises(ResourceLimit):
                DraftCursor(model, byte_limit=10)
            with self.assertRaises(InvalidRequest):
                DraftCursor(model, context=model.context + 1)
            with DraftCursor(model) as cursor:
                with self.assertRaises(InvalidRequest):
                    cursor.provider(model)
                for bad in other, special:
                    with self.assertRaises(InvalidModel):
                        cursor.provider(bad)
                for seq in [], [1, 2, -1], [1]*33:
                    with self.assertRaises(InvalidRequest):
                        cursor(seq)

                def nested(batch):
                    for again in cursor.clear, cursor.close:
                        with self.assertRaises(Conflict):
                            again()
                    return cursor((1,))

                with patch.object(model, "forward", nested):
                    with self.assertRaises(Conflict):
                        cursor((1,))
                self.assertEqual(cursor.cache.length("draft"), 0)
                cursor((3,))

    def test_greedy_interleaved(self):
        limits = Limits(max_sequences=4, max_batch=4, token_budget=12, prefill_chunk=4, speculation=3)
        requests = tuple(Request(f"r{i}", (1, 8, 3, 4, 5, i), Sampling(max_tokens=10,
                                 filters=Filters(temperature=0))) for i in range(3))
        with make() as target:
            with target.engine(pages=48, limits=replace(limits, speculation=0)) as engine:
                expected = [r.require_success().tokens for r in engine.generate(requests)]
            for seed in 1, 4:
                with make(seed) as draft, DraftCursor(draft, prefix_pages=8) as cursor:
                    provider = cursor.provider(target)
                    with target.engine(pages=48, limits=limits, drafter=provider, audit=True) as engine:
                        results = engine.generate(requests)
                        self.assertEqual([r.require_success().tokens for r in results], expected)
                        for item in results:
                            self.assertGreater(item.usage.proposed, 0)
                            if seed == 1:
                                self.assertEqual(item.usage.accepted, item.usage.proposed)
                            else:
                                self.assertLess(item.usage.accepted, item.usage.proposed)
                    self.assertGreater(cursor.stats().shared_tokens, 0)
                    cursor.cache.audit()

    def test_boundary_and_random_walk(self):
        rng = np.random.default_rng(10)
        for prefix in (0, 1, 4, 8):
            with make(page=4) as model, DraftCursor(model, prefix_pages=prefix) as cursor:
                seq = list(rng.integers(0, 20, size=32))
                for _ in range(22):
                    out = cursor(seq)
                    np.testing.assert_allclose(out, model.logits(seq)[-1], atol=7e-7)
                    cursor.cache.audit()
                    keep = int(rng.integers(0, len(seq) + 1))
                    seq = seq[:keep] + list(rng.integers(0, 20, size=int(rng.integers(1, 10))))
                    seq = seq[:32]
