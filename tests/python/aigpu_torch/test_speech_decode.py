# SPDX-License-Identifier: Apache-2.0
"""Decoder ABI, timed words, text segmentation and error reports."""

import itertools
import math
import unittest

import torch

from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.speech import CTC, Transcript
from aigpu_torch.speech.decode import Decoder, Hypothesis, Span, traceback_stride
from aigpu_torch.speech.metrics import Counts, ErrorRate, Summary, timing
from aigpu_torch.speech.text import FrameClock, Normalization, Vocabulary
from kernel_case import KernelCase, LIBRARY
from search_roundtrip import compare, run


class Search(KernelCase):
    def test_prefix(self):
        run(self.session)

    def test_exact_search(self):
        for frames in range(1, 6):
            for blank in (0, 1, 2):
                x = torch.randn(2, frames, 3).log_softmax(-1)
                transition = torch.randn(3, 3) * .1
                spec = Decoder.prefix(64, 32, timestamps=True, kind="log_probs", blank=blank, bonus=-.1)
                result = spec(self.session, x, transition=transition)
                compare(result, x, blank, transition, spec.bonus)
                self.assertEqual(result.mask().sum().item(), result.counts.sum().item())

    def test_greedy(self):
        x = torch.tensor([[1, 1, 0, 1, 2, 2], [2, 2, 0, 1, 1, 1]])
        logits = torch.nn.functional.one_hot(x, 3).half() * 5.
        spec = Decoder(timestamps=True)
        lengths = torch.tensor([6, 2])
        observed = spec(self.session, logits.to(self.device), lengths)
        self.assertEqual(observed.alignment.cpu().tolist(), [[[1, 1, 0, 1, 2, 2]], [[2, 2, 0, 0, 0, 0]]])
        a, b = observed.best()
        self.assertEqual(a.tokens, (1, 1, 2))
        self.assertEqual(b.tokens, (2,))
        self.assertEqual([(s.start, s.stop) for s in a.spans], [(0, 2), (3, 4), (4, 6)])
        self.assertGreater(a.spans[0].confidence, .95)
        self.assertEqual(observed.transcript().labels.cpu().tolist(), [[1, 1, 2], [2, 0, 0]])
        self.assertEqual(observed.mask().cpu().tolist(), [[True], [True]])
        locked = observed.transcript(timed=True)
        forced = Decoder.forced()(self.session, logits.to(self.device), lengths, targets=locked)
        self.check_close(forced.viterbi, observed.viterbi)
        self.check_close(forced.alignment, observed.alignment)

    def test_partial(self):
        spec = Decoder.forced(allow_missing=True)
        ref = Transcript.rows([[1, 1], [], [2]])
        x = torch.randn(3, 3, 3)
        lengths = torch.tensor([2, 0, 3])
        output = spec(self.session, x, lengths, targets=ref)
        self.assertEqual(output.counts.tolist(), [0, 1, 1])
        self.assertEqual(output.mask().tolist(), [[False], [True], [True]])
        self.assertIsNone(output.best()[0])
        self.assertEqual(output.best()[1].tokens, ())
        with self.assertRaises(ValueError):
            output.transcript()
        with self.assertRaises(KernelError):
            Decoder.forced()(self.session, x, lengths, targets=ref)
        scored = ErrorRate("token").evaluate([[1, 1], [], [2]], output)
        self.assertEqual(scored.top, Summary(3, 1, 1, Counts(1, 0, 2, 0)))
        self.assertEqual(scored.ranks, (None, 0, 0))

    def test_empty_forced(self):
        x = torch.randn(2, 4, 3)
        result = Decoder.forced()(self.session, x, targets=Transcript.rows([[], []]))
        self.check_close(result.viterbi[:, 0], x.log_softmax(-1)[:, :, 0].sum(1))
        self.assertEqual(result.transcript(timed=True).capacity, 0)

    def test_forced_likelihood(self):
        t = Transcript.padded(torch.tensor([[1, 2], [2, 2]]), first=torch.tensor([[0, 1], [0, 2]]),
                              stop=torch.tensor([[4, 6], [3, 5]]))
        x = torch.randn(2, 6, 3)
        loss = CTC(reduction="none")(self.session, x, t)
        prev = None
        for stride in (1, 2, 3, 4, 5, 6):
            result = Decoder.forced(stride=stride)(self.session, x, targets=t)
            self.check_close(result.likelihood[:, 0], -loss)
            if prev is not None:
                self.assertEqual(result.best(), prev)
            prev = result.best()

    def test_threshold(self):
        x = torch.tensor([[[0., 7., 2.], [7., 0., 1.], [0., 3., 6.]]])
        spec = Decoder.prefix(3, 3, top=1, threshold=.5)
        output = spec(self.session, x)
        self.assertEqual(tuple(output.counts.tolist()), (1,))
        self.assertEqual(output.best()[0].tokens, (1, 2))
        self.assertIsNone(output.best()[0].path_probability)
        self.assertFalse(output.timestamps)
        with self.assertRaises(ValueError):
            output.transcript(timed=True)

    def test_oracle(self):
        spec = Decoder.prefix(8, 5)
        output = spec(self.session, torch.tensor([[[0., 3., 2.]]]))
        lexicon = Vocabulary(("", "A", "B"))
        report = ErrorRate().evaluate(["B"], output, vocabulary=lexicon)
        self.assertEqual(report.top.counts.substitutions, 1)
        self.assertEqual(report.oracle.counts.matches, 1)
        self.assertEqual(report.ranks, (1,))

    def test_estimate(self):
        spec = Decoder.prefix(6, 3, timestamps=True)
        x = torch.randn(2, 12, 10, requires_grad=True)
        f = spec.estimate(self.session, x)
        with Session(LIBRARY, budget=Budget(staging_bytes=f.staging - 1)) as session:
            with self.assertRaises(ResourceError):
                spec(session, x)
            self.assertEqual(session.calls(), ())
        with Session(LIBRARY, budget=Budget(staging_bytes=f.staging)) as session:
            out = spec(session, x)
            self.assertFalse(out.likelihood.requires_grad)
            self.assertEqual(session.calls()[0].footprint, f)

    def test_validation(self):
        x = torch.randn(1, 3, 4)
        for fn in (lambda: Decoder("forced"), lambda: Decoder(kind="projected"),
                   lambda: Decoder.prefix(1, 2), lambda: Decoder.prefix(65536),
                   lambda: Decoder(allow_missing=True), lambda: Decoder(stride=3),
                   lambda: Decoder(timestamps=True, stride=4)(self.session, x),
                   lambda: Decoder()(self.session, x, targets=Transcript.rows([[1]])),
                   lambda: Decoder.forced()(self.session, x),
                   lambda: Decoder()(self.session, x, transition=torch.randn(4, 4)),
                   lambda: Decoder.prefix(2, top=4)(self.session, x)):
            with self.assertRaises(ValueError):
                fn()
        self.assertFalse(self.session.calls())


class Language(unittest.TestCase):
    def test_stride(self):
        for t in range(1, 700):
            def measure(k):
                return 2 * ((t + k - 1) // k) + k
            self.assertEqual(traceback_stride(t), min(range(1, t + 1), key=measure))

    def test_word_piece(self):
        table = Vocabulary(["", "▁hi", "gh", "▁", "lo", "w"], prefix="▁")
        self.assertEqual(table.encode(" high  low "), (1, 2, 3, 4, 5))
        self.assertEqual(table.decode([1, 2, 3, 4, 5]), "high low")
        self.assertEqual(table.transcripts(["low", "", "high"]).lengths.tolist(), [3, 0, 2])

    def test_global_segmentation(self):
        v = Vocabulary(("", "a", "ab", "bc", "cde", "de", "?", "|"), separator="|", unknown=6)
        self.assertEqual(v.encode("abc"), (1, 3))
        self.assertEqual(v.encode("abcde"), (2, 4))
        self.assertEqual(v.encode("a abc!"), (1, 7, 1, 3, 6))
        self.assertEqual(v.decode([1, 7, 1, 3, 6]), "a abc?")
        self.assertEqual(v.index("?"), 6)

    def test_unicode(self):
        normalize = Normalization("NFKC", casefold=True, punctuation="space")
        self.assertEqual(normalize("Hi!?  Auße～É\u0301"), "hi ausse~é\u0301")
        self.assertEqual(Normalization(punctuation="drop")("a.B"), "aB")
        v = Vocabulary(("é", "", " ", "a"), blank=1, separator=" ", normalize=normalize)
        self.assertEqual(v.encode("E\u0301 / A"), (0, 2, 3))
        self.assertEqual(v.decode(v.encode("E\u0301 / A")), "é a")

    def test_confidence(self):
        v = Vocabulary(("", "a", "b", "|"), separator="|")
        path = Hypothesis((1, 2, 3, 1), -3., (Span(1, 0, 2, -.5), Span(2, 3, 4, -.1),
                                                Span(3, 4, 5, -1.), Span(1, 6, 7, -.2)))
        out = v.utterance(path)
        self.assertAlmostEqual(out.words[0].confidence, math.exp(-.2))
        self.assertEqual(out.words[0].end_frame, 4)
        self.assertEqual(out.intervals(FrameClock(1000, 10), length=64), (("ab", 0., .04), ("a", .06, .064)))
        plain = v.utterance(Hypothesis(path.tokens, -1.))
        self.assertEqual(plain.text, out.text)
        with self.assertRaises(ValueError):
            plain.intervals(FrameClock(8, 1))

    def test_clock(self):
        c = FrameClock(16000, 160, 400, -200)
        d = c.downsample(2, kernel=3, dilation=2, left=1)
        self.assertEqual(d, FrameClock(16000, 320, 1040, -360))
        self.assertEqual(d.samples(0, 2), (0, 1000))
        self.assertEqual(d.samples(8, 9, length=1500), (1500, 1500))

    def test_vocabulary_bounds(self):
        for fn in (lambda: Vocabulary(["", "a", "a"]), lambda: Vocabulary(["", "b c"]),
                   lambda: Vocabulary(["", "a"], separator="|"),
                   lambda: Vocabulary(["", "a"], prefix="▁", separator="a"),
                   lambda: Vocabulary(["", "a"]).encode("b"),
                   lambda: Vocabulary(["", "a"]).decode([0]),
                   lambda: Vocabulary(["", "a"]).encode("a a"),
                   lambda: Vocabulary(["", "a"]).transcripts(["aaa", "a"], max_slots=5)):
            with self.assertRaises(ValueError):
                fn()


class Evaluation(unittest.TestCase):
    def test_edit_consistency(self):
        scorer = ErrorRate("token")
        strings = [x for k in range(5) for x in itertools.product((1, 2), repeat=k)]
        for ref, hyp in itertools.product(strings, repeat=2):
            result = scorer.align(ref, hyp)
            self.assertEqual(result.counts.distance, scorer.distance(ref, hyp))
            self.assertEqual(result.counts.reference, len(ref))
            self.assertEqual(result.counts.hypothesis, len(hyp))
            self.assertEqual(len(result.mapping()), len(ref))
            self.assertEqual(len(list(result.differences())), result.counts.distance)
            i = j = 0
            for edit in result.edits:
                self.assertEqual((edit.source, edit.destination), (i, j))
                i += edit.operation != "insert"
                j += edit.operation != "delete"

    def test_rates(self):
        scorer = ErrorRate()
        summary = scorer.corpus(["two words", "a", "", ""], ["two", "b", "c", None])
        self.assertEqual(summary.counts, Counts(1, 1, 1, 1))
        self.assertEqual(summary.counts.rate, 1.)
        self.assertEqual(summary.sequence_error_rate, 1.)
        self.assertEqual(summary.missing, 1)
        self.assertEqual(Counts().rate, 0.)
        self.assertEqual(Counts().recall, 1.)
        self.assertEqual(Counts().precision, 1.)
        self.assertEqual(Counts(insertions=3).rate, 3.)
        self.assertEqual(ErrorRate("character").distance("a b", "ab"), 1)
        self.assertEqual(ErrorRate("nonspace").distance("a b", "ab"), 0)
        with self.assertRaises(ValueError):
            scorer.corpus(["a"], [])
        with self.assertRaises(ValueError):
            ErrorRate(max_cells=3).distance("a", "a")

    def test_boundaries(self):
        ref = (("ab", 0., .5), ("c", .75, 1.), ("d", 1., 1.5))
        hyp = (("ab", 0., .25), ("d", 1., 1.5))
        result = timing(ref, hyp)
        self.assertEqual(result.mean_iou, .75)
        self.assertEqual(result.accuracy, .5)
        self.assertEqual(result.matched, 2)
        self.assertEqual(result.mean_stop_error, .125)
        self.assertEqual((result + result).mean_iou, result.mean_iou)
        self.assertIsNone(timing(ref, ()).mean_start_error)
        with self.assertRaises(ValueError):
            timing(ref, (("bad", 2., 1.),))
