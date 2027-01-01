# SPDX-License-Identifier: Apache-2.0
"""Scalar references, context handling, budget and checkpoint comparisons."""

from dataclasses import replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import numpy as np

from aigpu_serve.config import ModelConfig
from aigpu_serve.errors import InvalidRequest, NumericalError, ResourceLimit, StateError
from aigpu_serve.model import Decoder, ModelOptions, ScoredChunk
from aigpu_serve.parameters import Storage
from aigpu_serve.quality import CompareOptions, Document, compare, difference, plan
from aigpu_serve.quality.metrics import Totals
from aigpu_serve.quantize import Recipe, calibrate, convert
from aigpu_serve.scoring import Accumulator, score_tokens

from model_fixture import arrays, base, export


def scalar_law(logits):
    peak = float(max(logits))
    terms = [math.exp(float(x) - peak) for x in logits]
    return [p / math.fsum(terms) for p in terms]


def scalar_kl(p, q):
    return math.fsum(x * math.log(x / y) for x, y in zip(p, q))


class OneRow(unittest.TestCase):
    def test_against_independent_log_probs(self):
        rng = np.random.default_rng(42)
        for count in (1, 2, 9, 47, 1001):
            first, second = rng.normal(size=(2, count)).astype(np.float32)
            for k in (1, min(count, 6)):
                pair = difference(first, second, count - 1, top=k, position=11, start=2)
                p, q = scalar_law(first), scalar_law(second)
                middle = [(x + y) / 2 for x, y in zip(p, q)]
                self.assertAlmostEqual(pair.forward_kl, scalar_kl(p, q), places=14)
                self.assertAlmostEqual(pair.reverse_kl, scalar_kl(q, p), places=14)
                self.assertAlmostEqual(pair.js, (scalar_kl(p, middle) + scalar_kl(q, middle)) / 2, places=14)
                self.assertAlmostEqual(pair.variation, sum(abs(x - y) for x, y in zip(p, q)) / 2)
                self.assertAlmostEqual(pair.nll_delta, math.log(p[-1] / q[-1]))
                errors = [float(x) - float(y) for x, y in zip(first, second)]
                self.assertAlmostEqual(pair.squared_error, math.fsum(x * x for x in errors) / count)
                self.assertEqual(pair.peak_error, max(map(abs, errors)))
                a = sorted(range(count), key=lambda i: -p[i])
                b = sorted(range(count), key=lambda i: -q[i])
                self.assertEqual(pair.intersection, len(set(a[:k]).intersection(b[:k])))
                self.assertEqual(pair.reference.rank, 1 + a.index(count - 1))
                self.assertEqual(pair.candidate.context, 9)

    def test_large_scores_and_close_probabilities(self):
        bound = np.finfo(np.float32).max
        a = np.array([bound, -bound], np.float32)
        with np.errstate(all="raise"):
            pair = difference(a, a[::-1], 1)
            self.assertEqual(pair.forward_kl, 2 * float(bound))
            self.assertEqual(pair.variation, 1.)
            self.assertAlmostEqual(pair.js, math.log(2))
            self.assertEqual(pair.nll_delta, -2 * float(bound))
            self.assertEqual(pair.peak_error, 2 * float(bound))
            near = difference(np.zeros(2, np.float32), np.array([-1e-7, 1e-7], np.float32), 0)
            self.assertAlmostEqual(near.forward_kl / 5e-15, 1., places=6)
            self.assertAlmostEqual(near.js / 1.25e-15, 1., places=6)
            self.assertAlmostEqual(near.reverse_kl / 5e-15, 1., places=6)

    def test_loss_change_preserves_a_small_target_difference(self):
        first = np.array([2 ** 80, 0.], np.float32)
        second = np.array([2 ** 80, 1.], np.float32)
        item = difference(first, second, 1)
        self.assertEqual(item.nll_delta, -1.)
        totals = Totals(top=1, examples=1)
        totals.add(0, item)
        result = totals.result()
        self.assertEqual(result.reference.perplexity, math.inf)
        self.assertEqual(result.candidate.perplexity, math.inf)
        self.assertEqual(result.perplexity_ratio, math.exp(-1.))
        self.assertEqual(result.worst[0].nll_delta, -1.)
        self.assertEqual(difference(second, first, 1).nll_delta, 1.)

    def test_offsets_and_ties(self):
        values = np.array([3, 2, 3, 2, -7], np.float16)
        shifted = difference(values, values + 4, 2, top=3)
        self.assertEqual((shifted.reference_top, shifted.reference.rank), (0, 2))
        self.assertEqual((shifted.intersection, shifted.squared_error, shifted.peak_error), (3, 16., 4.))
        self.assertEqual((shifted.forward_kl, shifted.js, shifted.variation), (0., 0., 0.))
        pair = difference(values, values[::-1], 3, top=3)
        self.assertEqual((pair.intersection, pair.reference.rank, pair.candidate.rank), (2, 4, 4))

    def test_rejections(self):
        a = np.arange(4, dtype=np.float32)
        for bad in (a.reshape(2, 2), a[:3], a.astype(int), a.astype(float), [], 4):
            with self.assertRaises(InvalidRequest):
                difference(a, bad, 1)
        for value in (math.inf, -math.inf, math.nan):
            with self.assertRaises(NumericalError):
                difference(a, np.full_like(a, value), 1)
        for kw in ({"top": 0}, {"top": 5}, {"start": 1}, {"position": 0}):
            with self.assertRaises(InvalidRequest):
                difference(a, a, 0, **kw)


class Corpus(unittest.TestCase):
    def model(self, seed=2, *, context=6, tile=3, output=1 << 20, **config):
        model = ModelConfig.from_dict(base(**config))
        options = ModelOptions(context=context, page_size=2, max_batch_tokens=tile)
        return self.enterContext(Decoder.from_arrays(model, arrays(model, seed), options=options,
                                                     storage=Storage(output_bytes=output)))

    def test_identical_models_and_bounded_examples(self):
        left = self.model()
        right = self.model(context=8, tile=2)
        corpus = ([i % 20 for i in range(length)] for length in (15, 10))
        result = compare(left, right, corpus, options=CompareOptions(top=4, examples=4, stride=3))
        self.assertEqual((result.windows, result.documents, result.input_tokens, result.summary.count),
                         (6, 2, 25, 23))
        self.assertEqual((left.processed, right.processed), (result.forwarded,) * 2)
        self.assertEqual(result.layout.chunk, 2)
        metrics = result.summary
        self.assertEqual((metrics.mean_kl, metrics.logit_rms, metrics.logit_max), (0., 0., 0.))
        self.assertEqual((metrics.top_overlap, metrics.greedy_agreement, metrics.perplexity_ratio), (1., 1., 1.))
        self.assertEqual([x.position for x in metrics.worst], [1, 2, 3, 4])
        self.assertEqual(metrics.reference, metrics.candidate)
        self.assertEqual(metrics.describe()["worst"][2]["target"], 3)

    def test_independent_scoring_and_manual_windows(self):
        left, right = self.model(), self.model(98)
        docs = [Document([1, 6, 7, 8, 4, 2, 3, 9, 3, 5, 6, 7], 2),
                Document(list(range(14)), 8)]
        for stride in (1, 2, 6):
            options = CompareOptions(top=7, examples=6, stride=stride, chunk=2)
            report = compare(left, right, docs, options=options)
            summary = report.summary
            rows = []
            for model, scores in ((left, summary.reference), (right, summary.candidate)):
                acc = Accumulator()
                for doc in docs:
                    entries = list(score_tokens(model, doc.ids, prefix=doc.prefix, stride=stride, chunk=2))
                    acc.extend(entries)
                    if model is left:
                        rows.extend(entries)
                self.assertEqual(scores, acc.summary())
            self.assertAlmostEqual(summary.mean_nll_delta,
                                   summary.candidate.cross_entropy - summary.reference.cross_entropy)
            self.assertAlmostEqual(summary.perplexity_ratio,
                                   summary.candidate.perplexity / summary.reference.perplexity)
            self.assertEqual(summary.gained - summary.lost, summary.candidate.top1 - summary.reference.top1)
            self.assertEqual(summary.count, 16)
            self.assertGreater(summary.mean_kl, 0)
            self.assertLessEqual(summary.mean_js, math.log(2))
            self.assertEqual(summary.max_kl, summary.worst[0].kl)
            if stride == 1:
                for row in rows:
                    self.assertEqual(row.context, min(6, row.position))
                for item in summary.worst:
                    # Match the tiled first window to keep FP32 GEMM shapes
                    # identical even for a target in the middle of a tile.
                    inputs = docs[item.document].ids[:-1]
                    start = max(0, item.position - 6)
                    self.assertEqual(item.context_start, start)
                    ids = inputs[start:start + 6]
                    row = item.position - start - 1
                    p, q = (scalar_law(model.logits(ids, chunk=2)[row]) for model in (left, right))
                    self.assertAlmostEqual(item.kl, scalar_kl(p, q), places=12)

    def test_storage_constraints_and_invalid_inputs(self):
        first, second = self.model(), self.model(output=184)
        opts = CompareOptions()
        self.assertEqual(plan(first, second).chunk, 2)
        minimum = plan(first, second).metric_bytes + first.vocab * 16
        self.assertEqual(plan(first, second, replace(opts, row_bytes=minimum)).chunk, 1)
        for limits in ({"cache_bytes": 1}, {"row_bytes": minimum - 1}, {"tokens": 5},
                       {"documents": 1}, {"forwarded": 3}):
            with self.assertRaises(ResourceLimit):
                compare(first, second, [[1, 2, 3]] * 2, options=replace(opts, **limits))
        for invalid in ([], [[1]], [Document([1, 2, 3], 3)], [None], ["bad"], [[1, True]], [[-1, 2]]):
            with self.assertRaises(InvalidRequest):
                compare(first, second, invalid)
        for invalid in ({"top": 24}, {"stride": 7}, {"context": 7}, {"chunk": 0}, {"tokens": True}):
            with self.assertRaises(InvalidRequest):
                plan(first, second, replace(opts, **invalid))
        for invalid in ({"pad_token_id": 9}, {"eos_token_id": [2, 4]}, {"vocab_size": 24}):
            with self.assertRaises(InvalidRequest):
                plan(first, self.model(**invalid))

    def test_bad_stream_closes_both_generators(self):
        left, right = self.model(), self.model()
        closed = []
        original = left.chunks

        def record(*args, **kwargs):
            try:
                yield from original(*args, **kwargs)
            finally:
                closed.append("left")

        def wrong(*args, **kwargs):
            try:
                yield ScoredChunk(0, (7, 2), np.zeros((2, left.vocab), np.float32))
            finally:
                closed.append("right")

        with patch.object(left, "chunks", record), patch.object(right, "chunks", wrong):
            with self.assertRaises(StateError):
                compare(left, right, [[1, 2, 3]])
        self.assertCountEqual(closed, ["left", "right"])
        self.assertEqual(compare(left, right, [[1, 2, 3]]).summary.mean_kl, 0.)

    def test_packed_model_and_disjoint_measurement(self):
        path = Path(self.enterContext(TemporaryDirectory()))
        export(path / "a", base(num_hidden_layers=1, hidden_size=16, num_attention_heads=2,
                                intermediate_size=24), max_shard_bytes=5000)
        profile = calibrate(path / "a", [[1, 3, 4, 6], [1, 12, 10, 19]])
        recipe = Recipe(bits=3, group_size=8, reorder=True)
        convert(path / "a", path / "b", recipe, calibration=profile)
        with Decoder.open(path / "a") as left, Decoder.open(path / "b") as right:
            result = compare(left, right, [[1, 4, 3, 8, 9], [1, 9, 3, 5]])
            self.assertGreater(result.summary.mean_kl, 0)
            self.assertEqual(result.summary.count, 7)
            self.assertEqual(result.summary.worst, ())
            self.assertEqual(result.describe()["forwarded_per_decoder"], 7)
