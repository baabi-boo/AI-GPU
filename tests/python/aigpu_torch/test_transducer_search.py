# SPDX-License-Identifier: Apache-2.0
"""Time-synchronous prefix merging, streaming state and native joint scoring."""

from itertools import product
import math
from unittest.mock import patch

import torch

from aigpu_torch.audio.features import FeatureBatch
from aigpu_torch.recurrent import Recurrence
from aigpu_torch.speech.inference import Search
from aigpu_torch.speech.models import Stage, TransducerHead
from aigpu_torch.speech.text import FrameClock, Vocabulary
from aigpu_torch.speech.transducer import Transducer
from kernel_case import KernelCase


class SearchTests(KernelCase):
    def head(self, *, cell="gru", device="cpu"):
        return TransducerHead(self.session, 3, 3, 2, Stage(2, Recurrence(cell)), 3, start=3,
                              spec=Transducer(scale=.8, cap=2., blank=1), device=device).eval()

    def test_greedy_repeats(self):
        head = self.head()
        with torch.no_grad():
            head.joiner.projection.zero_()
            head.joiner.bias.copy_(torch.tensor([5., -2., 0.]))
        x = FeatureBatch(torch.randn(1, 3, 3))
        result = Search(symbols_per_frame=2, max_symbols=5)(head, x)[0][0]
        self.assertEqual(result.frames, (0, 0, 1, 1, 2))
        self.assertEqual(result.tokens, (0,) * 5)
        self.assertEqual(result.alignment_probability, 1.)
        v = Vocabulary(["a", "", "b"], blank=1)
        self.assertEqual(result.text(v), "aaaaa")
        self.assertEqual(result.intervals(v, FrameClock(10, 2)), (("aaaaa", 0., .6),))
        logits = (head.joiner.bias.detach() / 2.).tanh() * 2.
        scores = logits.log_softmax(0)
        self.assertAlmostEqual(result.score, float(5 * scores[0] + 3 * scores[1]), places=5)

    def test_empty(self):
        head = self.head()
        stream = Search(beam=3).start(head, 2)
        before = len(self.session.calls())
        out = stream.push(FeatureBatch(torch.randn(2, 3, 3), torch.tensor([0, 0])))
        self.assertEqual(before, len(self.session.calls()))
        self.assertEqual(stream.frames, (0, 0))
        self.assertEqual(stream.best()[1].tokens, ())
        self.assertEqual(out[0][0].score, 0.)

    def test_large_common_blank_cost(self):
        head = TransducerHead(self.session, 3, 2, 2, Stage(2), 3).eval()
        with torch.no_grad():
            head.joiner.projection.zero_()
            head.joiner.bias.copy_(torch.tensor([-2.**60, 0.]))
        features = FeatureBatch(torch.zeros(1, 2, 3))
        result = Search(beam=4, paths=3, symbols_per_frame=1)(head, features)[0]
        self.assertEqual([x.tokens for x in result], [(1,), (), (1, 1)])
        self.assertAlmostEqual(result[0].alignment_probability, .5)

    def test_oracle(self):
        head = self.head()
        frames = FeatureBatch(torch.randn(1, 2, 3))
        policy = Search(beam=16, paths=16, symbols_per_frame=1, max_symbols=3)
        observed = policy(head, frames)[0]
        # Exhaust all alignments with up to one symbol per frame.
        # Accumulate transcript probabilities directly in real space.
        expected = {}
        with torch.no_grad():
            encoded = head.project(frames)
            for path in product((None, 0, 2), repeat=2):
                labels = tuple(v for v in path if v is not None)
                prediction, state = head.predictor.begin(1)
                prob = 1.
                for t, token in enumerate(path):
                    if token is not None:
                        prob *= math.exp(float(head.log_probs(encoded[:, t], prediction)[0, token]))
                        prediction, state = head.predictor.step(torch.tensor([token]), state)
                    prob *= math.exp(float(head.log_probs(encoded[:, t], prediction)[0, 1]))
                expected.setdefault(labels, []).append(prob)
        self.assertEqual(len(observed), len(expected))
        self.assertEqual([v.tokens for v in observed], sorted(expected, key=lambda k: -sum(expected[k])))
        for item in observed:
            candidates = expected[item.tokens]
            self.assertAlmostEqual(item.score, math.log(sum(candidates)), places=6)
            self.assertAlmostEqual(item.viterbi, math.log(max(candidates)), places=6)
            self.assertAlmostEqual(item.alignment_probability, max(candidates) / sum(candidates), places=6)

    def test_ragged_chunks(self):
        for kind in ("lstm", "gru"):
            h = self.head(cell=kind, device=self.device)
            policy = Search(beam=3, paths=2, symbols_per_frame=2)
            x = torch.randn(2, 5, 3, device=self.device)
            clock = FrameClock(16000, 160)
            wanted = policy(h, FeatureBatch(x, torch.tensor([5, 3]), clock))
            stream = policy.start(h, 2)
            stream.push(FeatureBatch(x[:, :2], clock=clock))
            found = stream.push(FeatureBatch(x[:, 2:], torch.tensor([3, 1]), clock))
            self.assertEqual(stream.frames, (5, 3))
            self.assertEqual(stream.clock, clock)
            self.assertEqual(found, wanted)
            self.assertEqual(stream.results(), wanted)

    def test_bad_chunk(self):
        h = self.head()
        stream = Search(beam=3, max_scores=100).start(h, 1)
        batch = FeatureBatch(torch.rand(1, 2, 3), clock=FrameClock(10, 1))
        first = stream.push(batch)
        with self.assertRaises(ValueError):
            stream.push(FeatureBatch(torch.randn(1, 2, 3)))
        with self.assertRaises(ValueError):
            stream.push(FeatureBatch(torch.ones(1, 4, 3), clock=batch.clock))
        with patch.object(h, "log_probs", side_effect=RuntimeError("injected")):
            with self.assertRaises(RuntimeError):
                stream.push(batch)
        self.assertEqual(stream.results(), first)
        self.assertEqual(stream.frames, (2,))
        with torch.no_grad():
            h.joiner.bias.add_(1.)
        with self.assertRaisesRegex(ValueError, "changed"):
            stream.push(batch)
        self.assertEqual(stream.results(), first)

    def test_limits(self):
        h = self.head()
        with self.assertRaises(ValueError):
            Search(max_symbols=2, symbols_per_frame=1, max_prefix_slots=68).start(h, 32)
        with self.assertRaises(ValueError):
            Search(beam=5, max_prefix_slots=10).start(h, 1)
        with self.assertRaises(ValueError):
            Search(beam=1, paths=2)
        with self.assertRaises(ValueError):
            Search().start(h.train(), 1)
        self.assertFalse(self.session.calls())
