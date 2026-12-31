# SPDX-License-Identifier: Apache-2.0

from copy import copy, deepcopy
from dataclasses import replace
import math
import unittest

import numpy as np

from aigpu_serve import (Closed, Conflict, Decoder, Filters, Geometry, InvalidModel, InvalidRequest,
                         ModelConfig, ModelOptions, NumericalError, Request, ResourceLimit, Sampling,
                         StateError, TokenGraph)
from aigpu_serve.adapters import AdapterBank
from aigpu_serve.beam import BeamOptions, BeamSearch, beam_search, reserve
from aigpu_serve.engine import DeadlineExceeded
from aigpu_serve.guided import compile_guide, pattern
from aigpu_serve.tokenizer import ByteTokenizer

from adapter_fixture import make_adapter, merged
from model_fixture import arrays, base
from service_fixture import Alphabet


class Table:
    """Read the entire logical history back from the cache for every prediction."""

    context = 64

    def __init__(self, predict, *, vocab=5, page=3):
        self.predict = predict
        self.vocab = vocab
        self.geometry = Geometry(1, 1, 2, 2, page, "f32")
        self.seen = []
        self.batch_sizes = []

    def forward(self, batch):
        self.batch_sizes.append(batch.count)
        values = np.column_stack((batch.token_ids, batch.positions)).astype(np.float32)[:, None, :]
        batch.kv.write_batch(0, values, -values)
        scores = []
        for span in batch.spans:
            data = batch.kv.view(span.work.name).materialize(0)
            np.testing.assert_array_equal(data.keys, -data.values)
            np.testing.assert_array_equal(data.keys[:, 0, 1], np.arange(len(data.keys)))
            if span.work.predict:
                ids = tuple(map(int, data.keys[:, 0, 0]))
                self.seen.append(ids)
                scores.append(self.predict(ids))
        return np.array(scores, np.float64).reshape(batch.rows, self.vocab)


def formula(ids, size=5):
    # Deliberately use every position, including the shared prompt.
    key = sum((i + 7) * (token + 1) for i, token in enumerate(ids)) + len(ids) * 773
    return np.random.default_rng(key).normal(size=size) * 1.9


def reference(prompt, count, width, length_penalty, *, eos, size=5):
    """Simple full-prefix scorer. No production distribution, sampling or cache."""
    active = [((), 0.)]
    done = []
    for i in range(count):
        candidates = []
        for history, previous in active:
            logits = formula(prompt + history, size)
            norm = math.log(sum(math.exp(v) for v in logits))
            for token, value in enumerate(logits):
                candidates.append(((*history, token), previous + value - norm))
        candidates.sort(key=lambda item: -item[1])
        active = []
        for rank, (history, value) in enumerate(candidates):
            if history[-1] in eos or i == count - 1:
                if rank < width:
                    done.append((history, value / len(history) ** length_penalty))
            elif len(active) < width:
                active.append((history, value))
        if not active:
            break
    return sorted(done, key=lambda item: (-item[1], item[0]))[:width]


def req(prompt=(1, 4, 3, 0, 2), *, count=6, eos=(), **kw):
    return Request("demo", prompt, Sampling(max_tokens=count, eos=eos, **kw))


class SearchTests(unittest.TestCase):
    def check_result(self, result, gold):
        self.assertEqual([item.ids for item in result.items], [row[0] for row in gold])
        for answer, (_, score) in zip(result.items, gold, strict=True):
            self.assertAlmostEqual(answer.score, score, places=12)
            self.assertAlmostEqual(answer.logprob, sum(c.logprob for c in answer.choices), places=12)
            self.assertEqual(len(answer.ids), len(answer.parents))

    def test_microbatches_and_stop_bounds(self):
        prompt = (1, 2, 1, 3, 2)
        for penalty in (-1.5, 0, .7, 2.5):
            for eos in ((), (2,), (1, 3)):
                job = req(prompt, count=7, eos=eos)
                expected = reference(prompt, 7, 4, penalty, eos=eos)
                for batch, size in ((1, 2), (2, 5), (7, 1)):
                    with self.subTest(penalty=penalty, eos=eos, batch=batch, size=size):
                        model = Table(formula, page=size)
                        opts = BeamOptions(width=4, results=4, length_penalty=penalty,
                                           prefill_chunk=2, decode_batch=batch, audit=True)
                        result = beam_search(model, job, opts)
                        self.check_result(result, expected)
                        self.assertLessEqual(result.usage.peak_pages, result.reservation.pages)
                        self.assertEqual(sum(row == prompt for row in model.seen), 1)
                        self.assertLessEqual(max(model.batch_sizes), max(2, batch))
                        best = beam_search(model, job, replace(opts, results=1))
                        self.assertEqual(best.best.ids, expected[0][0])

    def test_prefix_once_and_cow(self):
        prompt = (4,) * 13
        job = req(prompt, count=5)
        model = Table(formula, page=4)
        opts = BeamOptions(width=3, prefill_chunk=5, decode_batch=2, audit=True)
        with BeamSearch(model, job, opts) as search:
            self.assertEqual(search.reservation.shared_prompt_pages, 3)
            self.assertEqual(search.reservation.branch_pages, 2)
            self.assertEqual(search.reservation.copy_pages, 1)
            self.assertEqual(search.reservation.pages, 10)
            self.assertEqual(search.step().round, 1)
            self.assertEqual(search.cache.stats().unique_pages, 4)
            self.assertEqual(search.cache.stats().logical_pages, 12)
            self.assertEqual(search.active, 3)
            result = search.finish()
            self.assertEqual(search.prefix, result.best.tokens)
            self.assertTrue(search.closed)
            self.assertEqual(search.cache.pool.available, search.reservation.pages)
            self.assertEqual(result.usage.forwarded_tokens, 13 + 4 * 3)
            self.assertEqual(result.usage.scored_rows, 1 + 4 * 3)
            self.assertEqual(result.usage.calls, 3 + 4 * 2)
            self.assertGreater(result.usage.copied_pages, 0)
            self.assertEqual(result.usage.forks, 4 * 3)
            self.assertIs(search.finish(), result)
            with self.assertRaises(Closed):
                search.step()

    def test_single_token_search_and_ties(self):
        model = Table(lambda ids: [0.] * 5)
        result = beam_search(model, req(count=1), BeamOptions(width=4, results=3, audit=True))
        self.assertEqual([item.ids for item in result.items], [(0,), (1,), (2,)])
        self.assertEqual(result.reservation.pages, 2)
        self.assertEqual(result.usage.forks, 0)
        deeper = beam_search(model, req(count=4), BeamOptions(width=4, results=3))
        self.assertEqual([x.ids for x in deeper.items], [(0, 0, 0, i) for i in range(3)])
        self.assertEqual(deeper.best.parents, (0, 0, 0, 0))

    def test_log_domain_underflow(self):
        model = Table(lambda ids: [0., -1300., -1000., -700., -1500.])
        result = beam_search(model, req(count=2, top_logprobs=3),
                             BeamOptions(width=4, results=4, stopping="never"))
        self.assertEqual([x.ids for x in result.items], [(0, 0), (0, 3), (3, 0), (0, 2)])
        self.assertEqual(result.items[-1].logprob, -1000.)
        self.assertEqual(result.items[-1].choices[0].alternatives[-1].token, 2)

    def test_stop_set_does_not_collapse_frontier(self):
        model = Table(lambda ids: [5., 4., 3., 2., 1.])
        opts = BeamOptions(width=2, results=2, stopping="never", audit=True)
        with BeamSearch(model, req(count=4, eos=(0, 1, 2)), opts) as search:
            first = search.step()
            self.assertEqual((first.active, first.finalized), (2, 2))
            search.finish()
        self.assertEqual({row[-1] for row in model.seen[1:3]}, {3, 4})
        fast = beam_search(model, req(count=4, eos=(0, 1, 2)), replace(opts, stopping="enough"))
        self.assertTrue(fast.early)
        self.assertEqual(fast.usage.rounds, 1)
        self.assertEqual([item.tokens for item in fast.items], [(), ()])

    def test_stream_stop_and_minimum_length(self):
        model = Table(lambda ids: [0, 1, 2, 3, 10])
        job = req(count=8, stop=((4, 4),), min_tokens=2)
        with BeamSearch(model, job, BeamOptions(width=1, audit=True)) as search:
            events = [search.step() for _ in range(4)]
            self.assertEqual([item.tokens for item in events], [(4,), (4,), (), ()])
            self.assertEqual(search.result.best.stop_tokens, (4, 4))
            self.assertEqual(search.result.best.tokens, (4, 4))
            self.assertEqual(search.result.best.finish, "stop")
            self.assertEqual(search.result.best.ids, (4,) * 4)

    def test_stable_prefix_and_guidance(self):
        codec = ByteTokenizer(vocab=264)
        opts = Sampling(max_tokens=9, eos=(2,), filters=Filters(temperature=0), top_logprobs=3)
        language = compile_guide(pattern(r"AB([a-z]|β){2,4}!"), codec, opts)
        request = Request("pattern", (33, 37), opts, grammar=language)
        with BeamSearch(Alphabet(), request, BeamOptions(width=4, results=3, audit=True)) as run:
            events = []
            while not run.done:
                events.append(run.step())
            self.assertEqual(events[0].tokens, codec.encode("A"))
            self.assertEqual(events[1].tokens, codec.encode("B"))
            self.assertEqual(tuple(t for event in events for t in event.tokens), run.result.best.tokens)
            self.assertEqual(len(run.result.items), 3)
            for item in run.result.items:
                self.assertTrue(language.accepts(item.tokens))
                self.assertRegex(codec.decode(item.tokens), "^AB([a-z]|β){2,4}!$")

    def test_failed_branch_does_not_drop_live_siblings(self):
        model = Table(lambda ids: [0, 1, 0, 2, 3])
        grammar = TokenGraph.choices([(3, 4), (4, 0)], 5)
        request = replace(req(count=2, blocked=(0,)), grammar=grammar)
        result = beam_search(model, request, BeamOptions(width=2, results=2))
        self.assertEqual(result.best.tokens, (3, 4))
        self.assertEqual(result.usage.dead_ends, 1)
        self.assertEqual(len(result.items), 1)
        without_path = replace(request, sampling=replace(request.sampling, blocked=(0, 4)))
        with self.assertRaisesRegex(InvalidRequest, "no beam"):
            beam_search(model, without_path)

    def test_greedy_margin_below_logprob_precision(self):
        scores = np.array([0., 1.e-20, -4., -4., -4.])
        filters = Filters(temperature=0.)
        law = filters.apply(scores)
        self.assertEqual(law.logprob(0), law.logprob(1))
        self.assertEqual(law.greedy, 1)
        model = Table(lambda ids: scores)
        one = beam_search(model, req(count=1, filters=filters), BeamOptions(width=1))
        self.assertEqual(one.best.ids, (1,))

    def test_greedy_compatibility(self):
        for vocab in (5, 10):
            cfg = ModelConfig.from_dict(base(vocab_size=vocab))
            with Decoder.from_arrays(cfg, arrays(cfg)) as model:
                for opts in (dict(eos=(2,)), dict(stop=((1, 3),)), dict(no_repeat_ngram=2),
                             dict(forbidden=((1, 2),), frequency_penalty=1.3)):
                    request = req(count=7, filters=Filters(temperature=0), **opts)
                    with model.engine(pages=8) as engine:
                        greedy, = engine.generate([request])
                    result = beam_search(model, request, BeamOptions(width=1, audit=True))
                    self.assertEqual(result.best.tokens, greedy.require_success().tokens)

    def test_branch_clone_with_constraints(self):
        model = Table(formula)
        request = req(count=8, no_repeat_ngram=2, forbidden=((1, 3), (2, 4)),
                      presence_penalty=1., repetition_penalty=1.3, bias=((0, .5),))
        result = beam_search(model, request, BeamOptions(width=4, results=4, audit=True))
        for item in result.items:
            pairs = list(zip(item.ids, item.ids[1:]))
            self.assertEqual(len(set(pairs)), len(pairs))
            self.assertFalse({(1, 3), (2, 4)}.intersection(pairs))

    def test_limits_before_forward(self):
        model = Table(formula)
        job = req()
        for changes in (dict(results=3, width=2), dict(stopping="maybe"), dict(width=True),
                        dict(audit=1), dict(prefill_chunk=0), dict(length_penalty=math.inf)):
            with self.assertRaises(InvalidRequest):
                BeamOptions(**changes)
        cap = reserve(model, job, BeamOptions())
        for name in ("history_items", "score_bytes", "kv_bytes"):
            with self.assertRaises(ResourceLimit):
                BeamSearch(model, job, BeamOptions(**{name: getattr(cap, name) - 1}))
        model.cache_page_limit = cap.pages - 1
        with self.assertRaises(InvalidRequest):
            BeamSearch(model, job)
        self.assertEqual(model.batch_sizes, [])

    def test_lifecycle(self):
        model = Table(formula)
        search = BeamSearch(model, req())
        with self.assertRaises(StateError):
            _ = search.result
        for operation in (copy, deepcopy):
            with self.assertRaises(TypeError):
                operation(search)
        search.step()
        search.close()
        search.close()
        search.audit()
        self.assertFalse(search.done)
        self.assertTrue(search.closed)
        with self.assertRaises(Closed):
            search.finish()

    def test_deadline_and_backend_errors(self):
        for code in ("nan", "wrong", "reentry", "cancel", "expired"):
            model = Table(formula)
            forward = model.forward
            t = [0.]
            search = BeamSearch(model, replace(req(count=5), timeout=.01), clock=lambda: t[0])
            search.step()

            def inject(batch):
                raw = forward(batch)
                if code == "nan":
                    raw[1, 2] = np.nan
                elif code == "wrong":
                    return raw[:-1]
                elif code == "reentry":
                    search.step()
                elif code == "cancel":
                    search.close()
                else:
                    t[0] = 1.
                return raw

            model.forward = inject
            expected = dict(nan=NumericalError, wrong=InvalidModel, reentry=Conflict,
                            cancel=Conflict, expired=DeadlineExceeded)[code]
            with self.subTest(code=code), self.assertRaises(expected):
                search.step()
            self.assertTrue(search.cache.closed)
            self.assertEqual(search.cache.stats().rollbacks, 1)
            self.assertFalse(search.done)
            search.audit()

    def test_single_adapter_pin_across_beams(self):
        for family in ("llama", "deepseek_v2"):
            config = ModelConfig.from_dict(base(family))
            values = arrays(config)
            first = make_adapter(config, strength=.24)
            second = make_adapter(config, seed=131, strength=.22)
            options = ModelOptions(page_size=3, latent_cache=family == "deepseek_v2")
            job = replace(req(count=6), adapter="news")
            opts = BeamOptions(width=4, results=3, audit=True, decode_batch=2)
            expected = merged(values, [(first, 1.)])
            with Decoder.from_arrays(config, expected, options=options) as fresh:
                reference = beam_search(fresh, replace(job, adapter=None), opts)
            with Decoder.from_arrays(config, values, options=options) as model, \
                    AdapterBank(config, max_bindings=1) as bank:
                old = bank.publish("news", first)
                with BeamSearch(model, job, opts, adapters=bank) as search:
                    self.assertEqual(search.revisions, (old,))
                    search.step()
                    bank.publish("news", second, expected=old.version)
                    self.assertEqual(bank.snapshot().references, 1)
                    self.assertEqual(bank.snapshot().retired, 1)
                    result = search.finish()
                    self.assertEqual(bank.snapshot().retired, 0)
                for item, ref in zip(result.items, reference.items, strict=True):
                    self.assertEqual(item.ids, ref.ids)
                    self.assertAlmostEqual(item.score, ref.score, delta=3.e-6)


if __name__ == "__main__":
    unittest.main()
