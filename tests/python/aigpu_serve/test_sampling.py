# SPDX-License-Identifier: Apache-2.0
import math
import random
import unittest

import numpy as np

from aigpu_serve.decoding import History, Patterns, StreamStop, TokenGraph
from aigpu_serve.distribution import Distribution, Filters, ordered_top
from aigpu_serve.errors import InvalidRequest, NumericalError, ResourceLimit, StateError
from aigpu_serve.sampling import Processor, Sampler, Sampling
from aigpu_serve.speculative import (DraftWindow, ModelDraft, Offer, PromptLookup,
                                      SpeculationStats, _most_recent, verify)


def hot(ids, vocab):
    values = np.zeros((len(ids), vocab), np.float64)
    for index, token in enumerate(ids):
        values[index, token] = 20
    return values


def greedy(prompt=(), vocab=8, **kwargs):
    return Sampler(prompt, vocab, Sampling(filters=Filters(temperature=0), **kwargs))


class MatchTests(unittest.TestCase):
    def test_overlap(self):
        patterns = Patterns([[2, 0], [1, 2, 0], [0], [2, 3, 1, 2, 4]], 6)
        node = patterns.start([2, 3, 1, 2])
        self.assertEqual(patterns.blocked(node), (0, 4))
        self.assertEqual(patterns.matched(patterns.step(node, 0)), (1, 2, 0))
        stream = StreamStop(patterns)
        self.assertEqual(stream.push(2), ())
        self.assertEqual(stream.push(3), ())
        self.assertEqual(stream.push(1), ())
        self.assertEqual(stream.push(2), ())
        clone = stream.clone()
        self.assertEqual(stream.push(0), (2, 3))
        self.assertEqual(stream.match, (1, 2, 0))
        self.assertEqual(clone.push(4), ())
        self.assertEqual(clone.match, (2, 3, 1, 2, 4))
        with self.assertRaises(StateError):
            clone.push(2)

    def test_random_stream(self):
        rng = random.Random(7833)
        for _ in range(120):
            seq = [rng.randrange(6) for _ in range(100)]
            rules = [tuple(rng.randrange(6) for _ in range(rng.randrange(1, 9))) for _ in range(12)]
            machine = StreamStop(Patterns(rules, 6))
            emitted = []
            for end, token in enumerate(seq, 1):
                emitted.extend(machine.push(token))
                matches = [p for p in rules if tuple(seq[max(0, end-len(p)):end]) == p]
                if matches:
                    winner = max(matches, key=len)
                    self.assertEqual(machine.match, winner)
                    self.assertEqual(emitted, seq[:end-len(winner)])
                    break
                self.assertFalse(machine.closed)
            else:
                emitted.extend(machine.finish())
                self.assertEqual(emitted, seq)

    def test_history(self):
        rng = random.Random(81)
        for n in range(1, 6):
            history = History([1, 3], 6, ngram=n, forbidden=Patterns([[2, 2], [1, 3, 4]], 6))
            seq = [1, 3]
            for _ in range(300):
                if len(seq) > 2 and rng.random() < .45:
                    self.assertEqual(history.pop(), seq.pop())
                else:
                    seq.append(rng.randrange(6))
                    history.push(seq[-1])
                blocked = set()
                for i in range(len(seq) + 1 - n):
                    if seq[i:i + n - 1] == seq[len(seq) - n + 1:]:
                        blocked.add(seq[i + n - 1])
                if seq[-1] == 2:
                    blocked.add(2)
                if seq[-2:] == [1, 3]:
                    blocked.add(4)
                self.assertEqual(history.excluded(), blocked)
                self.assertEqual(history.sequence, seq)
                self.assertEqual(sum(history.output_counts.values()), len(seq) - 2)
            self.assertEqual(history.clone().excluded(), history.excluded())
            history.truncate(0)
            with self.assertRaises(StateError):
                history.pop()

    def test_graph(self):
        graph = TokenGraph.choices([[1, 2], [1, 2, 3], [4]], 6)
        sampler = Sampler([0], 6, Sampling(filters=Filters(0), eos=[0]), graph=graph)
        self.assertEqual(sampler.next(np.array([40., 21, 2, 3, 4, 5])).tokens, (1,))
        self.assertEqual(sampler.next(np.arange(6.)).tokens, (2,))
        checkpoint = sampler.bookmark()
        self.assertEqual(sampler.next(np.arange(6.)).tokens, (3,))
        self.assertEqual(sampler.next(np.arange(6.)).finish, "stop")
        self.assertEqual(sampler.visible, (1, 2, 3))
        sampler.restore(checkpoint)
        self.assertEqual(sampler.next(np.zeros(6)).finish, "stop")
        self.assertEqual(sampler.visible, (1, 2))
        with self.assertRaises(InvalidRequest):
            TokenGraph([{1: 1}, {2: 1}], [0], 6)


class LawTests(unittest.TestCase):
    def test_probabilities(self):
        rng = np.random.default_rng(43)
        for n in (1, 4, 9, 40, 1501):
            scores = rng.integers(-6, 7, n).astype("f8")
            for k in (1, 3, 19, 1900):
                expected = sorted(range(n), key=lambda i: (-scores[i], i))[:k]
                self.assertEqual(ordered_top(scores, k).tolist(), expected)
                for p in (1.0, .95, .2):
                    law = Filters(temperature=.6, top_k=k, top_p=p).apply(scores)
                    total = math.fsum(math.exp(scores[i] / .6) for i in expected)
                    mass = 0
                    result = np.zeros(n)
                    for i in expected:
                        result[i] = math.exp(scores[i] / .6)
                        mass += result[i] / total
                        if p < 1 and mass >= p:
                            break
                    result /= result.sum()
                    np.testing.assert_allclose(law.probabilities, result, atol=1e-14)

    def test_tail(self):
        law = Distribution.from_scores(np.array([0., -40, -2000]))
        self.assertLess(law.logprob(0), 0)
        self.assertAlmostEqual(law.logprob(0) * math.exp(40), -1.)
        self.assertEqual(law.logprob(2), -2000)
        self.assertEqual(law.probability(2), 0)
        law = Distribution.from_weights(np.array([0., 1, 0, 3]))
        self.assertEqual(law.quantile(0.), 1)
        self.assertEqual(law.quantile(.25), 3)
        self.assertEqual(law.quantile(math.nextafter(1., 0.)), 3)
        self.assertEqual([t.token for t in law.top(3)], [3, 1])
        with self.assertRaises(InvalidRequest):
            law.quantile(1)
        with self.assertRaises(InvalidRequest):
            law.residual(law)

    def test_filters(self):
        scores = np.log(np.array([.55, .3, .1, .05]))
        for filters in (Filters(min_p=.2), Filters(epsilon=.11), Filters(top_p=.8)):
            law = filters.apply(scores)
            np.testing.assert_allclose(law.probabilities, np.array([.55, .3, 0, 0]) / .85)
        law = Filters(typical_p=.1).apply(scores)
        entropy = -sum(p * math.log(p) for p in np.exp(scores))
        self.assertEqual(law.mode, int(np.argmin(np.abs(scores + entropy))))
        greedy_law = Filters(0.).apply(scores)
        self.assertAlmostEqual(greedy_law.logprob(0), math.log(.55))
        self.assertEqual(greedy_law.probability(0), 1.)
        self.assertEqual(Filters(epsilon=1).apply(scores).probability(0), 1.)

    def test_penalty(self):
        opts = Sampling(repetition_penalty=2, frequency_penalty=.25, presence_penalty=.5,
                        forbidden=[[3, 1]], bias={2: 2.0}, allowed=[1, 2, 3, 4], eos=(4,), min_tokens=2)
        proc = Processor([1, 1, 2], 5, opts)
        raw = np.array([2., -1, 2, -2, 7])
        np.testing.assert_array_equal(proc.process(raw), [-np.inf, -2, 2, -2, -np.inf])
        proc.push(3)
        np.testing.assert_array_equal(proc.process(raw), [-np.inf, -np.inf, 2, -4.75, -np.inf])
        proc.push(3)
        np.testing.assert_array_equal(proc.process(raw), [-np.inf, -np.inf, 2, -5, 7])
        proc.truncate(0)
        np.testing.assert_array_equal(raw, [2., -1, 2, -2, 7])
        self.assertEqual(proc.generated, 0)

    def test_validation(self):
        for bad in ({"top_k": True}, {"temperature": -1}, {"top_p": 0}, {"min_p": math.nan}):
            with self.assertRaises(InvalidRequest):
                Filters(**bad)
        for bad in ({"max_tokens": 0}, {"seed": -1}, {"bias": [(1, 0), (1, 2)]},
                    {"forbidden": ((),)}, {"eos": [False]}, {"allowed": []}, {"top_logprobs": 257}):
            with self.assertRaises(InvalidRequest):
                Sampling(**bad)
        sampler = greedy(vocab=3, allowed=[1], forbidden=[[1]])
        with self.assertRaises(InvalidRequest):
            sampler.next(np.zeros(3))
        for raw in ([np.nan, 1.0], [1., np.inf]):
            with self.assertRaises(NumericalError):
                Filters().apply(np.array(raw))
        with self.assertRaises(NumericalError):
            Processor([0], 2, Sampling(repetition_penalty=10)).process(np.array([-1.e308, 1.]))
        with self.assertRaises(InvalidRequest):
            greedy(vocab=4, eos=[9])


class SamplerTest(unittest.TestCase):
    def test_stream(self):
        sampler = greedy(eos=(7,), stop=[[2, 3, 4], [2, 4]], top_logprobs=2)
        steps = [sampler.next(row) for row in hot([1, 2, 3, 2, 4], 8)]
        self.assertEqual([item.tokens for item in steps], [(1,), (), (), (2, 3), ()])
        self.assertEqual(sampler.visible, (1, 2, 3))
        self.assertEqual(steps[-1].stop_tokens, (2, 4))
        self.assertEqual(len(steps[-1].selected.as_record()["top_logprobs"]), 2)
        sampler = greedy(eos=[7], stop=[[2, 3]])
        self.assertFalse(sampler.next(hot([2], 8)[0]).tokens)
        self.assertEqual(sampler.next(hot([7], 8)[0]).tokens, (2,))
        self.assertEqual(sampler.visible, (2,))
        self.assertEqual(sampler.finish, "stop")

    def test_length(self):
        sampler = greedy(max_tokens=2, min_tokens=1, stop=[[2, 2]])
        for scores in hot([2, 2], 8):
            sampler.next(scores)
        self.assertEqual(sampler.finish, "length")
        self.assertEqual(sampler.visible, (2, 2))
        with self.assertRaises(StateError):
            sampler.next(np.ones(8))

    def test_rng(self):
        sampler = Sampler([], 12, Sampling(seed=813, max_tokens=60, frequency_penalty=.4))
        uniform = np.zeros(12)
        first = sampler.next(uniform)
        self.assertEqual(first.generated, 1)
        marker = sampler.bookmark()
        twin = sampler.clone()
        for _ in range(40):
            self.assertEqual(sampler.next(uniform), twin.next(uniform))
        after = sampler.bookmark()
        with self.assertRaises(StateError):
            twin.restore(marker)
        sampler.restore(marker)
        for _ in range(40):
            sampler.next(uniform)
        self.assertEqual(sampler.visible, twin.visible)
        with self.assertRaises(StateError):
            sampler.restore(after)


class SpeculativeTest(unittest.TestCase):
    def test_prompt_lookup(self):
        for history in ([0, 1, 2, 0, 1], [1] * 39, [2, 3, 2, 3, 0, 2, 3], list(range(20))):
            for w in range(1, len(history)):
                for window in (1, 7, 40):
                    expected = next((i+w for i in range(len(history)-w-1,
                                    max(-1, len(history)-w-1-window), -1)
                                    if history[i:i+w] == history[-w:]), None)
                    self.assertEqual(_most_recent(history, w, lookback=window), expected)
        sampler = greedy([0, 1, 2, 3, 4, 0, 1])
        offers = PromptLookup().propose(sampler, 3)
        self.assertEqual([p.token for p in offers], [2, 3, 4])
        result = verify(sampler, offers, hot([2, 3, 4, 6], 8))
        self.assertEqual(result.ids, (2, 3, 4, 6))
        self.assertTrue(result.bonus)
        self.assertEqual(result.discard, 0)

    def test_rejection(self):
        sampler = greedy(eos=[6])
        offers = tuple(Offer(i) for i in (0, 1, 2))
        result = verify(sampler, offers, hot([0, 3, 2, 4], 8))
        self.assertEqual(result.ids, (0, 3))
        self.assertEqual(result.discard, 2)
        self.assertTrue(result.rejected)
        eos = verify(sampler, [Offer(6), Offer(3)], hot([6, 3, 4], 8))
        self.assertEqual(eos.ids, (6,))
        self.assertEqual(eos.finish, "stop")
        self.assertEqual(eos.discard, 1)
        self.assertFalse(eos.emitted)
        self.assertFalse(eos.bonus)

    def test_randomized_acceptance(self):
        # Evaluate the exact mixture analytically and then sample it with
        # independent target/draft RNGs. The draft is deliberately biased.
        p = np.array([.22, .08, .5, .2])
        q = np.array([.5, .35, .09, .06])
        target, draft = (Distribution.from_weights(x) for x in (p, q))
        residual = target.residual(draft)
        overlap = target.overlap(draft)
        expected = np.minimum(p, q) + (1 - overlap) * residual.probabilities
        np.testing.assert_allclose(expected, p)
        rng = np.random.default_rng(313)
        sampler = Sampler([], 4, Sampling(max_tokens=12000, seed=444))
        counts = np.zeros_like(p)
        stats = SpeculationStats()
        for _ in range(3500):
            offer = Offer(draft.draw(rng), draft)
            result = verify(sampler, [offer], np.stack([np.log(p), np.log(p)]))
            counts[result.ids[0]] += 1
            stats.record(result)
        self.assertAlmostEqual(stats.acceptance_rate, overlap, delta=.035)
        self.assertAlmostEqual(stats.tokens_per_pass, 1 + overlap, delta=.035)
        np.testing.assert_allclose(counts / counts.sum(), p, atol=.025, rtol=0)

    def test_model_draft(self):
        sampler = Sampler([1, 2, 3], 5, Sampling(max_tokens=10, seed=22))
        model = ModelDraft(lambda _: np.arange(5.))
        first = model.propose(sampler, 2)
        second = model.propose(sampler, 2)
        self.assertEqual([i.token for i in first], [i.token for i in second])
        self.assertFalse(sampler.ids)
        result = verify(sampler, first, np.tile(np.arange(5.), (3, 1)))
        self.assertEqual(result.accepted, 2)
        window = DraftWindow(3, patience=1)
        self.assertEqual(window.observe(result), 2)
        with self.assertRaises(ResourceLimit):
            ModelDraft(lambda _: np.empty(5), byte_limit=4).propose(sampler, 2)

    def test_failure_atomic(self):
        sampler = Sampler([2, 3], 4, Sampling(max_tokens=4))
        twin = sampler.clone()
        scores = np.array([[-np.inf, 1., -np.inf, -np.inf], [np.nan, 0., 2., 4.]])
        with self.assertRaises(NumericalError):
            verify(sampler, [Offer(1)], scores)
        self.assertFalse(sampler.ids)
        for _ in range(4):
            self.assertEqual(sampler.next(np.ones(4)), twin.next(np.ones(4)))
