# SPDX-License-Identifier: Apache-2.0
"""Dense feature oracles, masks, frequency geometry and differentiable history."""

from itertools import product

import torch

from aigpu_torch.audio import Fourier, STFT
from aigpu_torch.audio.features import FeatureBatch, Moments, Splice
from aigpu_torch.audio.frontend import Augment, CausalNormalization, Frontend
from aigpu_torch.audio.mel import FilterBank, Mel
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.speech.text import FrameClock
from kernel_case import KernelCase, LIBRARY
from mel_roundtrip import bank, reference, run


class Bank(KernelCase):
    def test_native(self):
        run(self.session)

    def test_generated(self):
        for scale, area, fft in product(("htk", "slaney", "linear"), (True, False), (32, 79)):
            spec = Mel(fft, 12, scale=scale, low=30., high=7700., area=area,
                       cepstra=5, lifter=10., order=2, compression="log1p")
            expected = bank(spec)
            self.check_close(spec.filters(self.session), expected.float(), atol=2.e-7)
            x = torch.randn(2, 6, spec.bins, 2)
            output, table = spec(self.session, x, return_bank=True)
            self.check_close(output, reference(spec, x, expected))
            self.check_close(table, expected.float())
            self.assertEqual(output.shape, (2, 6, 3, 5))

    def test_compression(self):
        for compression, order in product(("identity", "log", "log10", "decibel", "log1p"), range(3)):
            spec = Mel(7, 5, scale="custom", compression=compression, order=order, gain=.75,
                       top=0. if compression == "identity" else .9, bias=.25)
            args = dict(x=(torch.rand(3, 6, 4) + .05).requires_grad_(), w=torch.rand(5, 4, requires_grad=True))
            lengths = torch.tensor([0, 6, 4])
            self.compare(args, lambda x, w: reference(spec, x, w, lengths),
                         lambda x, w: spec(self.session, x, lengths, filters=w))

    def test_nonconstant_projection(self):
        x = torch.tensor([[[2., 1.], [1., 1.]]])
        spec = Mel(2, 2, scale="custom", compression="log", minimum=.25, top=2.**-80, gain=2.**80,
                   power=1., cepstra=2, order=1, radius=1)
        y = spec(self.session, x, filters=torch.eye(2))
        self.assertAlmostEqual(y[0, 0, 0, 1].item(), 2.**-.5, places=5)
        self.assertAlmostEqual(y[0, 1, 1, 0].item(), -.5 * 2.**-.5, places=5)

    def test_tied_maximum(self):
        spec = Mel(2, 2, scale="custom", compression="log", minimum=.125, power=1., top=1.)
        x = torch.tensor([[[1., 1.], [.125, 0.]]], requires_grad=True)
        y = spec(self.session, x, filters=torch.eye(2))
        y.sum().backward()
        self.check_close(x.grad, torch.tensor([[[2., 2.], [0., 0.]]]))

    def test_half_and_custom(self):
        spec = Mel(8, 4, scale="custom", power=1.5, cepstra=3, ortho=False)
        f = torch.rand(4, 5, device=self.device, requires_grad=True)
        for kind in (torch.float16, torch.bfloat16):
            x = torch.rand(3, 2, 5, dtype=kind, device=self.device, requires_grad=True)
            estimate = spec.estimate(self.session, x, filters=f)
            values, weights = spec(self.session, x, filters=f, return_bank=True)
            self.assertEqual(values.dtype, torch.float32)
            self.assertFalse(weights.requires_grad)
            values.sum().backward()
            self.assertEqual(x.grad.dtype, kind)
            self.assertEqual(self.session.calls()[-1].footprint, estimate)

    def test_filter_module(self):
        spec = Mel(32, 5, scale="linear", order=1)
        layer = FilterBank(self.session, spec, trainable=True, device=self.device)
        expected = spec.filters(self.session).clamp_min(1.e-7)
        self.check_close(layer.weights, expected)
        x = torch.rand(2, 3, 17, device=self.device)
        y, w = layer(x, return_bank=True)
        self.assertEqual(y.shape, (2, 3, 10))
        self.assertEqual(y.device, w.device)
        self.assertFalse(w.requires_grad)
        y.square().sum().backward()
        self.assertTrue(torch.isfinite(layer.raw.grad.cpu()).all())
        with torch.no_grad():
            layer.raw.add_(-.1 * layer.raw.grad)
        self.assertFalse((layer.weights.cpu() < 0.).any())
        self.assertEqual(set(layer.state_dict()), {"raw"})
        fixed = FilterBank(self.session, spec, filters=expected)
        self.assertEqual(set(fixed.state_dict()), {"fixed"})
        self.assertEqual(fixed(x.cpu(), flatten=False).shape, (2, 3, 2, 5))

    def test_admission(self):
        spectrum = torch.randn(2, 4, 9, 2)
        spec = Mel(16, 20)
        normal = spec.estimate(self.session, spectrum)
        with Session(LIBRARY, budget=Budget(staging_bytes=normal.staging)) as limited:
            with self.assertRaises(ResourceError):
                spec(limited, spectrum, return_bank=True)
            spec(limited, spectrum)
        with self.assertRaises(KernelError):
            Mel(16, 20, require_nonempty=True).filters(self.session)
        with self.assertRaises(KernelError):
            spec.custom()(self.session, spectrum, filters=-torch.ones(spec.shape))

    def test_validation(self):
        for options in (dict(power=0.), dict(low=700., high=200.), dict(high=8100.), dict(lifter=.1),
                        dict(ortho=True), dict(order=1, radius=0), dict(scale="custom", area=True),
                        dict(compression="identity", top=1.), dict(minimum=0.), dict(cepstra=9)):
            with self.assertRaises(ValueError):
                Mel(16, 8, **options)
        spec = Mel(16, 8)
        x = torch.randn(2, 4, 8, 2)
        with self.assertRaises(ValueError):
            spec(self.session, x)
        with self.assertRaises(ValueError):
            spec.custom().filters(self.session)


class FrontendCase(KernelCase):
    def pipeline(self, **kw):
        return Frontend(Fourier(self.session, STFT(8, 2)), FilterBank(self.session, Mel(
            8, 3, scale="linear", order=1, compression="log1p")), **kw)

    def test_full(self):
        net = self.pipeline(normalize="variance", splice=Splice(1, 1, stride=2),
                            augment=Augment(frames=3, bands=2))
        signal = torch.randn(3, 16, requires_grad=True, device=self.device)
        lengths = torch.tensor([16, 11, 0])
        seed = torch.Generator().manual_seed(932)
        a, masks = net(signal, lengths, generator=seed, return_masks=True)
        b = net(signal, lengths, masks=masks)
        self.assertEqual(a.data.shape, (3, 5, net.output_size))
        self.assertEqual(a.clock, net.clock)
        self.assertEqual(a.lengths.cpu().tolist(), [5, 3, 0])
        self.check_close(a.data, b.data, atol=0., rtol=0.)
        a.data.square().sum().backward()
        self.assertEqual(signal.grad.cpu()[1, 11:].count_nonzero().item(), 0)
        self.assertEqual(signal.grad.cpu()[2].count_nonzero().item(), 0)
        net.eval()
        with self.assertRaises(ValueError):
            net(signal, lengths, masks=masks)
        net(signal, lengths)

    def test_calibrate(self):
        net = self.pipeline(normalize="global_variance")
        x = torch.randn(3, 15)
        lengths = torch.tensor([14, 15, 10])
        stats = net.calibrate([(x[:2], lengths[:2]), (x[2:], lengths[2:])])
        full = net.extract(x, lengths)
        expected = torch.cat(list(full.segments())).double()
        restored = Moments.from_state_dict(stats.state_dict())
        self.check_close(restored.mean, expected.mean(0))
        self.check_close(restored.variance, expected.var(0, correction=0))
        normalized = torch.cat(list(net(x, lengths, stats=restored).segments()))
        self.check_close(normalized.mean(0), torch.zeros(normalized.shape[-1]))
        with self.assertRaises(ValueError):
            net(x, lengths)
        with self.assertRaises(ValueError):
            net.calibrate([])

    def test_splice(self):
        data = torch.arange(1., 9.).reshape(2, 4, 1)
        source = FeatureBatch(data, torch.tensor([3, 1]), FrameClock(16000, 160))
        for padding, first, end, short in (
                ("zero", [0., 1., 2.], [2., 3., 0.], [0., 5., 0.]),
                ("border", [1., 1., 2.], [2., 3., 3.], [5., 5., 5.]),
                ("reflect", [2., 1., 2.], [2., 3., 2.], [5., 5., 5.])):
            out = Splice(1, 1, stride=2, padding=padding)(source)
            self.assertEqual(out.lengths.tolist(), [2, 1])
            self.assertEqual(out.data.tolist(), [[first, end], [short, [0.] * 3]])
            self.assertEqual(out.clock, FrameClock(16000, 320, 480, -160))
        with self.assertRaises(ValueError):
            Splice(2, 2, max_elements=5)(source)

    def test_padding(self):
        x = torch.randn(3, 5, 3, requires_grad=True)
        with torch.no_grad():
            x[0, 3:] = torch.nan
            x[1] = torch.inf
        f = FeatureBatch(x, torch.tensor([3, 0, 5]))
        output = f.normalize()
        self.assertTrue(output.data.isfinite().all())
        self.assertTrue(f.padded().isfinite().all())
        self.assertEqual(f.statistics().count, 8)
        output.data.square().sum().backward()
        self.assertTrue(x.grad.isfinite().all())
        self.assertFalse(x.grad[1].any())

    def test_chunk_statistics(self):
        for n, variance in product((1, 2, 5, 30), (False, True)):
            first = FeatureBatch(torch.randn(3, 4, 2, requires_grad=True), torch.tensor([4, 0, 2]))
            second = FeatureBatch(torch.randn(3, 3, 2, requires_grad=True), torch.tensor([3, 0, 2]))
            norm = CausalNormalization(n, variance, max_elements=14)
            a, state = norm(first)
            b, final = norm(second, state)
            complete, _ = norm(first.concatenate(second))
            joined = a.concatenate(b)
            self.check_close(joined.data, complete.data)
            self.assertLess(final.time, max(2, n))
            seed = torch.randn_like(complete.data)
            variables = (first.data, second.data)
            ref = torch.autograd.grad(complete.data, variables, seed)
            got = torch.autograd.grad(joined.data, variables, seed)
            for lhs, rhs in zip(got, ref):
                self.check_close(lhs, rhs)
            _, truncated = norm(first, detach=True)
            self.assertFalse(truncated.data.requires_grad)

    def test_moment_edges(self):
        init = Moments.empty(2)
        with self.assertRaises(ValueError):
            _ = init.variance
        with self.assertRaises(ValueError):
            Moments.measure(torch.tensor([[float("nan")]]))
        with self.assertRaises(ValueError):
            init.merge(Moments.empty(3))
        one = Moments.measure(torch.ones(1, 2))
        self.assertEqual(one.merge(init).count, 1)
        with self.assertRaises(ValueError):
            CausalNormalization(5, max_elements=1)(FeatureBatch(torch.ones(1, 5, 3)))

    def test_half_causal_pullback(self):
        x = torch.zeros((1, 5, 1), dtype=torch.float16, requires_grad=True)
        seed = torch.tensor([0., 300., 600., 300., 0.]).reshape_as(x).half()
        norm = CausalNormalization(2, max_elements=2)
        first, state = norm(FeatureBatch(x[:, :3]))
        second, _ = norm(FeatureBatch(x[:, 3:]), state)
        combined = first.concatenate(second)
        full, _ = norm(FeatureBatch(x))
        expected, _ = CausalNormalization(2)(FeatureBatch(x))
        wanted = torch.autograd.grad(expected.data, x, seed)[0]
        self.assertTrue(torch.isfinite(wanted).all())
        for mode, batch in (("one", full), ("split", combined)):
            with self.subTest(mode=mode):
                self.check_close(torch.autograd.grad(batch.data, x, seed)[0], wanted, atol=0., rtol=0.)

    def test_global_center(self):
        a = Moments.measure(torch.full((71, 1), 29. * 2.**60))
        b = Moments.measure(torch.full((29, 1), -71. * 2.**60))
        merged = a.merge(b)
        self.assertEqual(merged.mean.item(), 0.)
        self.assertEqual(b.merge(a).mean.item(), 0.)
        batch = FeatureBatch(torch.zeros((1, 1, 1)))
        self.assertEqual(batch.normalize(variance=False, global_stats=merged).data.item(), 0.)
