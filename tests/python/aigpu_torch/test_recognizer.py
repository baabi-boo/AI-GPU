# SPDX-License-Identifier: Apache-2.0
"""Acoustic model training, inference, padding and stateful prediction."""

import torch
from torch.nn import functional as F

from aigpu_torch.audio import Fourier, STFT
from aigpu_torch.audio.features import FeatureBatch, Splice
from aigpu_torch.audio.frontend import Frontend
from aigpu_torch.audio.mel import FilterBank, Mel
from aigpu_torch.kernels import Session
from aigpu_torch.recurrent import Recurrence
from aigpu_torch.speech import CTC, Transcript
from aigpu_torch.speech.batch import Batching
from aigpu_torch.speech.models import Classifier, Encoder, Predictor, Recognizer, Stage, TransducerHead
from aigpu_torch.speech.text import FrameClock, Vocabulary
from aigpu_torch.speech.transducer import Transducer
from kernel_case import KernelCase, LIBRARY
from recognizer_roundtrip import run
from transducer_roundtrip import reference


class Recognition(KernelCase):
    alphabet = Vocabulary(["", "a", "b", "c"])

    def test_live_client(self):
        run(self.session)

    def test_context(self):
        enc = Encoder(self.session, 3, [
            Stage(4, Recurrence("lstm", "both"), projection=2, peephole=True, splice=Splice(1, 2, stride=3)),
            Stage(4, residual=True),
        ])
        batch = FeatureBatch(torch.randn(3, 11, 3, requires_grad=True), torch.tensor([11, 5, 0]),
                             FrameClock(16000, 160))
        (result, states), trace = enc(batch, return_layers=True)
        self.assertEqual(result.lengths.tolist(), [4, 2, 0])
        self.assertEqual(result.clock, FrameClock(16000, 480, 640, -160))
        self.assertEqual(result.clock, trace[0].clock)
        self.assertEqual(len(states), 2)
        self.assertEqual(len(trace), 2)
        self.assertIs(result, trace[1])
        self.assertTrue(torch.equal(result.lengths, enc.output_lengths(batch.lengths)))
        self.assertFalse(enc.streamable)
        result.data.square().sum().backward()
        self.assertEqual(batch.data.grad[1, 5:].count_nonzero(), 0)
        self.assertEqual(batch.data.grad[2].count_nonzero(), 0)
        with self.assertRaises(ValueError):
            enc(batch, state=states)

    def test_chunked_encoder(self):
        enc = Encoder(self.session, 2, [Stage(3, Recurrence("lstm")), Stage(3, residual=True)])
        x = torch.randn(2, 9, 2, requires_grad=True)
        y = enc(FeatureBatch(x)).frames.data
        a = enc(FeatureBatch(x[:, :5]))
        b = enc(FeatureBatch(x[:, 5:]), a.state)
        z = torch.cat((a.frames.data, b.frames.data), dim=1)
        self.check_close(y, z)
        seed = torch.randn_like(y)
        operands = (x, *enc.parameters())
        for g, h in zip(torch.autograd.grad(y, operands, seed), torch.autograd.grad(z, operands, seed)):
            self.check_close(g, h)

    def test_preflight(self):
        net = Predictor(self.session, 4, 3, Stage(4), 3)
        net.network.max_tokens = 2
        symbols = torch.empty(3, dtype=torch.int32, device="meta")
        with self.assertRaisesRegex(ValueError, "prediction batch"):
            net.step(symbols)
        enc = Encoder(self.session, 2, [Stage(3), Stage(2, splice=Splice(stride=2))])
        enc.layers[1].max_tokens = 3
        with self.assertRaisesRegex(ValueError, "acoustic stage"):
            enc(FeatureBatch(torch.ones(2, 3, 2)))
        self.assertFalse(self.session.calls())
        self.assertEqual(enc(FeatureBatch(torch.ones(2, 2, 2))).frames.time, 1)

    def test_invalid_stage(self):
        for kw in (dict(size=0), dict(size=3, projection=1), dict(size=2, peephole=True),
                   dict(size=4, dropout=.2), dict(size=2, splice=Splice(stride=2), residual=True)):
            with self.assertRaises(ValueError):
                Stage(**kw)
        with self.assertRaises(ValueError):
            Encoder(self.session, 2, [Stage(4, residual=True)])
        with self.assertRaises(ValueError):
            Encoder(self.session, 2, [])

    def test_prefix(self):
        network = Predictor(self.session, 4, 3, Stage(3, Recurrence("lstm")), 4, start=4)
        y = Transcript(torch.tensor([[1, 1, 2], [3, -2, -1]]), torch.tensor([3, 1]))
        ids, lengths = network.prefix(y)
        self.assertEqual(ids.tolist(), [[4, 1, 1, 2], [4, 3, 4, 4]])
        self.assertEqual(lengths.tolist(), [4, 2])
        dense = network(y)
        p, state = network.begin(2)
        self.check_close(p, dense[:, 0])
        for i, token in enumerate([1, 1, 2], 1):
            p, state = network.step(torch.tensor([token, 3]), state)
            self.check_close(p[0], dense[0, i])
            if i == 1:
                self.check_close(p[1], dense[1, 1])
        with self.assertRaises(ValueError):
            network.step(torch.tensor([0, 3]), state)
        with self.assertRaises(ValueError):
            network.step(torch.tensor([1, 3]))
        for label in (0, -1, 4):
            with self.assertRaises(ValueError):
                network.prefix(Transcript(torch.tensor([[label]]), torch.tensor([1])))

    def test_joint_score(self):
        spec = Transducer(blank=2, reduction="none", scale=.7, cap=2.3, delay=.3)
        for mode in ("tanh", "silu", "linear", "relu"):
            head = TransducerHead(self.session, 3, 4, 2, Stage(3), 4, spec=spec, activation=mode)
            with torch.no_grad():
                head.joiner.bias.uniform_(-.6, .4)
                head.joiner.joint_bias.normal_()
            f = FeatureBatch(torch.randn(2, 3, 3, requires_grad=True), torch.tensor([3, 2]))
            y = Transcript.padded(torch.tensor([[1, 1], [0, -1]]), torch.tensor([2, 1]))
            a = head.project(f)
            b = head.predictor(y)
            j = head.joiner
            result = head(f, y, posterior=True)
            expected = reference(spec, y, f.lengths, encoder=a, predictor=b, projection=j.projection,
                                 joint_bias=j.joint_bias, bias=j.bias, activation=mode)
            for actual, desired in zip(result, expected):
                self.check_close(actual, desired)
            params = (f.data, *head.parameters())
            a_grad = torch.autograd.grad(result.loss.sum(), params)
            b_grad = torch.autograd.grad(expected.loss.sum(), params)
            for lhs, rhs in zip(a_grad, b_grad):
                self.check_close(lhs, rhs)
            z = a[:, 0] + b[:, 0] + j.joint_bias
            z = {"relu": F.relu, "silu": F.silu, "tanh": torch.tanh, "linear": lambda x: x}[mode](z)
            score = F.linear(z, j.projection) * spec.scale + j.bias
            log_p = (spec.cap * (score / spec.cap).tanh()).log_softmax(-1)
            self.check_close(head.log_probs(a[:, 0], b[:, 0]), log_p)

    def test_hybrid(self):
        s = self.session
        frontend = Frontend(Fourier(s, STFT(8, 2)), FilterBank(s, Mel(
            8, 3, scale="linear", compression="log1p")), normalize="mean")
        model = Recognizer(Encoder(s, 3, [Stage(4, splice=Splice(0, 1, stride=2))], device=self.device),
                           self.alphabet, frontend=frontend,
                           classifier=Classifier(s, 4, 4, batches=Batching(1), device=self.device),
                           transducer=TransducerHead(s, 4, 4, 3, Stage(3), 4, device=self.device),
                           ctc_weight=.25)
        x = torch.randn(2, 17, requires_grad=True, device=self.device)
        w = torch.rand(2, requires_grad=True, device=self.device)
        lens = torch.tensor([17, 13])
        output = model(x, ["ab", "a"], lens, weights=w, posterior=True)
        self.check_close(output.loss, .25 * output.ctc.loss + .75 * output.transducer.loss)
        output.loss.backward()
        for t in (x, w, *model.parameters()):
            self.assertTrue(torch.isfinite(t.grad).all().item())
        self.assertEqual(x.grad.cpu()[1, 13:].count_nonzero(), 0)
        with self.assertRaises(ValueError):
            model.decode(x, lens)
        model.eval()
        words = model.transcribe(x, lens, targets=["ab", "a"])
        self.assertEqual([a[0].text for a in words], ["ab", "a"])
        self.assertTrue(words[0][0].words[0].confidence is not None)

    def test_ctc_search(self):
        s = self.session
        cls = Classifier(s, 3, 4, objective=CTC(scale=.8, cap=1.7))
        rec = Recognizer(Encoder(s, 3, [Stage(3)]), self.alphabet, classifier=cls).eval()
        self.assertEqual(cls.decoder().scale, cls.objective.scale)
        x = torch.randn(2, 6, 3)
        out = rec.decode(x, search=cls.decoder("prefix", beam=4, paths=2))
        self.assertEqual(out.counts.tolist(), [2, 2])
        self.assertEqual(rec(x, ["ab", "ca"]).ndim, 0)
        self.assertIsNone(rec(x, ["ab", "ca"], details=True).transducer)

    def test_transducer_only(self):
        s = self.session
        rec = Recognizer(Encoder(s, 2, [Stage(3)]), self.alphabet,
                         transducer=TransducerHead(s, 3, 4, 2, Stage(2), 3))
        x = torch.randn(2, 4, 2)
        out = rec(x, ["", "aa"], details=True)
        self.assertIsNone(out.ctc)
        self.assertIs(out.loss, out.transducer)
        with self.assertRaises(ValueError):
            rec.eval().decode(x)

    def test_mismatch(self):
        enc = Encoder(self.session, 2, [Stage(3)])
        with Session(LIBRARY) as other:
            with self.assertRaises(ValueError):
                Recognizer(enc, self.alphabet, classifier=Classifier(other, 3, 4))
        for c in [Classifier(self.session, 3, 3), Classifier(self.session, 2, 4),
                  Classifier(self.session, 3, 4, objective=CTC(blank=1))]:
            with self.assertRaises(ValueError):
                Recognizer(enc, self.alphabet, classifier=c)
        with self.assertRaises(ValueError):
            Recognizer(enc, self.alphabet, classifier=Classifier(self.session, 3, 4), ctc_weight=1.)
