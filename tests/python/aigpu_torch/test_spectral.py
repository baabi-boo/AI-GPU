# SPDX-License-Identifier: Apache-2.0
"""Verify native short-time transforms, PyTorch conventions and stream boundaries."""

from dataclasses import replace
import itertools
import unittest

import torch

from aigpu_torch.audio import Fourier, STFT, as_complex, as_pairs, istft, stft
from aigpu_torch.audio.stream import StreamingFourier
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from kernel_case import KernelCase, LIBRARY
from spectral_roundtrip import oracle, run, synthesis


class Geometry(unittest.TestCase):
    def test_frames(self):
        for n, hop, center, pad in itertools.product((1, 4, 5, 8), (1, 3, 6), (False, True), (False, True)):
            s = STFT(n, hop, center=center, pad_end=pad)
            lengths = torch.arange(30)
            self.assertEqual(s.frame_lengths(lengths).tolist(), [s.frames(i) for i in range(30)])
            for k in range(1, 30):
                if s.frames(k):
                    left, right = s.sample_range(s.frames(k))
                    self.assertLessEqual(left, k)
                    self.assertLessEqual(k, right)
                    self.assertEqual(s.frames(left), s.frames(right))
                    self.assertNotEqual(s.frames(left - 1), s.frames(k))
                    self.assertNotEqual(s.frames(right + 1), s.frames(k))
        with self.assertRaises(ValueError):
            STFT(4, center=True, pad_end=True).sample_range(1)

    def test_frequency_layout(self):
        x = torch.randn(2, 5, 6, dtype=torch.complex64)
        torch.testing.assert_close(as_complex(as_pairs(x.conj())), x.conj())
        v = torch.randn(13)[1:].view(1, 1, 6, 2)
        self.assertEqual(v.storage_offset(), 1)
        torch.testing.assert_close(torch.view_as_real(as_complex(v)), v.transpose(-3, -2))
        self.assertEqual(STFT(9, 2, 5).clock(16000).offset, -2)

    def test_invalid(self):
        for options in (dict(window=10), dict(hop=0), dict(preemphasis=1.01), dict(padding="wrap"),
                        dict(mode="custom", symmetric=True), dict(mode="other"), dict(center=1)):
            with self.assertRaises(ValueError):
                STFT(8, **options)


class Spectra(KernelCase):
    def test_live(self):
        run(self.session)

    def test_families(self):
        for n, window, mode, symmetric in itertools.product(
                (6, 7, 8), (5, 6), ("rectangular", "hann", "hamming", "blackman", "blackman_harris",
                                     "bartlett"), (False, True)):
            s = STFT(n, 3, window, mode, symmetric=symmetric)
            x = torch.randn(2, 17)
            self.check_close(s(self.session, x), oracle(s, x.double()).float())

    def test_analysis_gradients(self):
        for padding, one in itertools.product(("reflect", "zero", "circular", "border"), (True, False)):
            spec = STFT(7, 3, 5, "custom", padding=padding, preemphasis=.15, one_sided=one, pad_end=True)
            values = dict(x=torch.randn(2, 10, requires_grad=True), w=torch.randn(5, requires_grad=True))
            self.compare(values, lambda x, w: oracle(spec, x.double(), w.double()).float(),
                         lambda x, w: spec(self.session, x, coefficients=w))

    def test_synthesis_gradients(self):
        for n, one in itertools.product((6, 7, 8), (False, True)):
            s = STFT(n, 2, n, "custom", one_sided=one, preemphasis=-.25, unitary=True)
            x = torch.randn(2, s.frames(11), s.bins, 2, requires_grad=True)
            w = torch.linspace(.5, 1., n).requires_grad_()
            self.compare(dict(x=x, w=w),
                         lambda x, w: synthesis(s, x.double(), 11, w.double())[0].float(),
                         lambda x, w: s.inverse(self.session, x, 11, coefficients=w))

    def test_uncovered(self):
        s = STFT(5, 5, center=False, symmetric=True, preemphasis=.5)
        x = torch.randn(1, 12)
        spec, env = s(self.session, x, envelope=True)
        with self.assertRaises(KernelError):
            s.inverse(self.session, spec, 12)
        y, more = s.inverse(self.session, spec, 12, allow_gaps=True, minimum=.1, envelope=True)
        reference, _ = synthesis(s, spec.double(), 12, minimum=.1)
        self.check_close(y, reference.float())
        self.check_close(more, env)
        self.assertEqual(y[0, 0].item(), 0.)

    def test_unequal_lengths(self):
        s = STFT(6, 2, mode="hamming", preemphasis=.3)
        x = torch.randn(4, 10, requires_grad=True)
        lengths = torch.tensor([0, 1, 8, 10])
        p = s(self.session, x, lengths=lengths)
        restored = s.inverse(self.session, p, 10, lengths=lengths)
        mask = torch.arange(10)[None, :] < lengths[:, None]
        self.check_close(restored, x * mask)
        restored.sum().backward()
        self.check_close(x.grad, mask.float())
        rows = s.frame_lengths(lengths)
        for i, row in enumerate(rows):
            self.assertEqual(p[i, row:].count_nonzero().item(), 0)
            if row:
                self.check_close(p[i:i + 1, :row], s(self.session, x[i:i + 1, :lengths[i]]))

    def test_torch_shapes(self):
        for n, batch in itertools.product((8, 9), (False, True)):
            x = torch.randn((2, 25) if batch else (25,), requires_grad=True)
            w = torch.hamming_window(n)
            p = stft(self.session, x, n, 3, window=w)
            ref = torch.stft(x, n, 3, window=w, return_complex=True)
            self.check_close(p, ref)
            self.check_close(istft(self.session, p, n, 3, window=w, length=25), x)
            self.check_close(istft(self.session, p, n, 3, window=w),
                             torch.istft(ref, n, 3, window=w))
            g = torch.randn_like(p)
            self.check_close(torch.autograd.grad(p, x, g)[0], torch.autograd.grad(ref, x, g)[0])

    def test_custom_module(self):
        s = STFT(5, mode="custom")
        w = torch.rand(5)
        m = Fourier(self.session, s, coefficients=w, trainable=True)
        self.assertEqual(set(m.state_dict()), {"coefficients"})
        self.assertIn("trainable=True", repr(m))
        x = torch.randn(1, 9)
        m(x).square().sum().backward()
        self.assertGreater(m.coefficients.grad.abs().sum().item(), 0.)
        self.assertFalse(w.requires_grad)
        m = Fourier(self.session, s, coefficients=w)
        self.assertFalse(list(m.parameters()))

    def test_limits(self):
        s = STFT(17, 3)
        x = torch.randn(1, 18)
        limit = s.estimate(self.session, x, envelope=True)
        with Session(LIBRARY, budget=Budget(staging_bytes=limit.staging - 1)) as constrained:
            with self.assertRaises(ResourceError):
                s(constrained, x, envelope=True)
            self.assertFalse(constrained.calls())
        with self.assertRaises(ValueError):
            s(self.session, x, coefficients=torch.ones(17))
        with self.assertRaises(ValueError):
            s(self.session, x, lengths=torch.tensor([-1]))
        with self.assertRaises(ValueError):
            s.inverse(self.session, s(self.session, x), 1)
        with self.assertRaises(KernelError):
            s(self.session, x, lengths=torch.tensor([19]))


class Streams(KernelCase):
    def test_boundaries(self):
        for n, hop, pad, a in itertools.product((4, 5), (1, 3, 4), (True, False), (0., .75)):
            s = STFT(n, hop, center=False, mode="hamming", padding="zero", pad_end=pad, preemphasis=a)
            engine = Fourier(self.session, s)
            stream = StreamingFourier(engine, max_frames=2)
            x = torch.randn(2, 31)
            expected = engine(x)
            pieces = list(stream.transform_chunks(x.split((1, 3, 6, 2, 14, 5), dim=1)))
            for part in pieces:
                self.check_close(part.spectrum, expected[:, part.first:part.stop], atol=0., rtol=0.)
                self.assertLess(part.state.tail.shape[1], n + hop)
            self.check_close(torch.cat([p.spectrum for p in pieces], dim=1), expected, atol=0., rtol=0.)

    def test_pullback(self):
        s = STFT(6, 2, center=False, mode="custom", padding="zero", preemphasis=.4, pad_end=True)
        engine = Fourier(self.session, s, coefficients=torch.rand(6), trainable=True).to(self.device)
        x = torch.randn((1, 15), requires_grad=True, device=self.device)
        target = engine(x)
        chunks = StreamingFourier(engine, max_frames=1)
        pieces = [a.spectrum for a in chunks.transform_chunks(x.split(5, dim=1))]
        y = torch.cat(pieces, dim=1)
        seed = torch.randn_like(y)
        wanted = torch.autograd.grad(target, (x, engine.coefficients), seed)
        actual = torch.autograd.grad(y, (x, engine.coefficients), seed)
        for a, b in zip(actual, wanted):
            self.check_close(a, b)

    def test_invalid_continuation(self):
        s = STFT(8, 3, center=False, padding="zero", pad_end=True)
        stream = StreamingFourier(Fourier(self.session, s))
        part = stream.push(torch.ones(1, 4, requires_grad=True))
        self.assertEqual(part.stop, 0)
        state = part.state.detach()
        self.assertFalse(state.tail.requires_grad)
        with self.assertRaises(ValueError):
            stream.push(torch.ones(1, 5), replace(state, frames=1))
        with self.assertRaises(ValueError):
            stream.push(torch.ones(2, 5), state)
        done = stream.finish(state)
        self.assertEqual(done.stop, 1)
        with self.assertRaises(ValueError):
            stream.finish(done.state)
        with self.assertRaises(ValueError):
            stream.push(torch.ones(1, 3), done.state)
        with self.assertRaises(ValueError):
            StreamingFourier(Fourier(self.session, STFT(4)))

    def test_half_overlap_gradient(self):
        spec = STFT(2, 1, mode="rectangular", center=False)
        layer = Fourier(self.session, spec)
        x = torch.ones(1, 3, dtype=torch.float16, requires_grad=True)
        chunks = StreamingFourier(layer)
        y = torch.cat([p.spectrum for p in chunks.transform_chunks(x.split((2, 1), 1))], dim=1)
        grad = torch.zeros_like(y)
        grad[..., 0] = torch.tensor([[40000., -40000.], [-40000., -40000.]])
        ref = torch.autograd.grad(layer(x), x, grad)[0]
        self.assertEqual(ref.count_nonzero().item(), 0)
        self.check_close(torch.autograd.grad(y, x, grad)[0], ref)

    def test_half_window_gradient(self):
        spec = STFT(2, 2, mode="custom", center=False)
        layer = Fourier(self.session, spec, coefficients=torch.ones(2).half(), trainable=True)
        x = torch.ones(1, 4)
        chunks = StreamingFourier(layer)
        y = torch.cat([p.spectrum for p in chunks.transform_chunks(x.split(2, 1))], dim=1)
        grad = torch.zeros_like(y)
        grad[..., 0] = torch.tensor([[40000., 40000.], [-40000., -40000.]])
        ref = torch.autograd.grad(layer(x), layer.coefficients, grad)[0]
        self.assertEqual(ref.count_nonzero().item(), 0)
        self.check_close(torch.autograd.grad(y, layer.coefficients, grad)[0], ref)

    def test_window_version(self):
        s = STFT(3, 1, mode="custom", center=False)
        layer = Fourier(self.session, s, coefficients=torch.ones(3).half(), trainable=True)
        stream = StreamingFourier(layer)
        first = stream.push(torch.ones(1, 4))
        first.spectrum.sum().backward()
        state = first.state.detach()
        second = stream.push(torch.ones(1, 2), state)
        second.spectrum.sum().backward()
        with torch.no_grad():
            layer.coefficients.add_(.5)
        with self.assertRaisesRegex(ValueError, "window changed"):
            stream.finish(second.state)
        with self.assertRaisesRegex(ValueError, "type changed"):
            stream.push(torch.ones(1, 4).half(), state)
