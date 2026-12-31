# SPDX-License-Identifier: Apache-2.0
import dataclasses
import itertools
import unittest

import torch
from torch import nn
import torch.nn.functional as F

from conv_roundtrip import sample
from kernel_case import KernelCase
from patch_roundtrip import exercise
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.vision import PatchCodec, Patches, PoolNd, Pooling, Window, taper


class Settings(unittest.TestCase):
    def test_invalid_definitions(self):
        for settings in (dict(kernel_size=2, output_size=2), dict(output_size=2, stride=2),
                         dict(output_size=2, include_pad=True), dict(output_size=3, indexed=True),
                         dict(output_size=(3,), rank=2), dict(kernel_size=2, power=2),
                         dict(kernel_size=2, temperature=1.), dict(kernel_size=2, divisor=1),
                         dict(kernel_size=2, indexed=1), dict(kernel_size=2, ceil_mode=True, boundary="circular")):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                Pooling("max", **settings)
        for op in (lambda: Pooling("softmax", 1, temperature=0.),
                   lambda: Pooling("rms", 1, return_indices=True),
                   lambda: Pooling("lp", 1, power=128.5),
                   lambda: Patches.resolve((2,), 1, order="rows"),
                   lambda: Patches(Window.resolve((2,), 2, transpose=True)),
                   lambda: taper((2, 2), sigma=.3),
                   lambda: taper((2,), "gaussian", sigma=.001)):
            with self.assertRaises(ValueError):
                op()

    def test_separable_tapers(self):
        for name in ("sine", "hann", "flat", "gaussian"):
            outer = taper((3, 4), name)
            self.assertTrue(bool((outer > 0).all()))
            torch.testing.assert_close(outer, taper((3,), name)[:, None] * taper((4,), name))
            torch.testing.assert_close(outer, torch.flip(outer, (0, 1)))


class Analysis(KernelCase):
    def test_pipeline(self):
        self.assertLess(max(exercise(self.session)["errors"].values()), 3.e-6)

    def test_patch_orders(self):
        x = sample(2, 3, 5, 6).to(self.device)
        ref = F.unfold(x.cpu(), (2, 3), dilation=(1, 2), stride=(2, 1), padding=1)
        orders = ("columns", "tokens", "channel_taps", "channel_sites")
        base = Patches.resolve((5, 6), (2, 3), stride=(2, 1), padding=1, dilation=(1, 2))
        for order, other in itertools.product(orders, repeat=2):
            op = dataclasses.replace(base, order=order)
            with self.subTest(order=order, other=other):
                y = op.extract(self.session, x)
                self.assertEqual(y.shape, op.patch_shape(3, 2))
                self.check_close(op.reorder(y, "columns"), ref)
                target = dataclasses.replace(base, order=other)
                z = op.reorder(y, other)
                self.check_close(target.reorder(z, order), y)
                reconstructed = target.fold(self.session, z)
                self.check_close(reconstructed, F.fold(ref, (5, 6), (2, 3), dilation=(1, 2),
                                                      padding=1, stride=(2, 1)))

    def test_weighted_multichannel(self):
        mask = torch.rand(2, 12) > .25
        op = Patches.resolve((4, 5), 2, order="tokens", indexed=True)

        def reference(x, weight, enabled):
            values = F.unfold(x, 2)
            w = weight.reshape(1, -1, 1).expand(1, -1, 12)
            if w.size(1) == 4:
                w = w.repeat(1, 3, 1)
            gain = w * enabled[:, None]
            denominator = F.fold(gain.square(), (4, 5), 2) + .2
            return F.fold(values * gain.square(), (4, 5), 2) / denominator

        def run(x, **options):
            p = op.extract(self.session, x, **options)
            return op.fold(self.session, p, normalization="energy", epsilon=.2, **options)

        for shape in ((2, 2), (3, 4), (3, 2, 2)):
            self.compare(dict(x=sample(2, 3, 4, 5), weight=sample(*shape), enabled=mask), reference, run)

    def test_spatial_ranks(self):
        for size in ((6,), (4, 5), (3, 4, 5)):
            for boundary in ("reflect", "zeros", "replicate", "circular"):
                op = Patches.resolve(size, 3, padding=1, layout="channels_last", boundary=boundary,
                                     order="channel_sites")
                image = sample(*size, 2)
                columns = op.extract(self.session, image)
                probe = sample(*columns.shape)
                image_grad = torch.autograd.grad(columns, image, probe)[0]
                self.check_close(image_grad, op.fold(self.session, probe))
                self.check_close(op.fold(self.session, columns, normalization="mean"), image)
                self.check_close(op.coverage(self.session, 2),
                                 torch.autograd.grad(op.extract(self.session, image).sum(), image)[0])

    def test_uncovered_and_empty_energy(self):
        op = Patches.resolve((5,), 2, stride=3)
        x = sample(1, 5)
        w = torch.zeros(2, requires_grad=True)
        y = op.extract(self.session, x, weight=w)
        z = op.fold(self.session, y, weight=w, normalization="energy")
        self.check_close(z, torch.zeros_like(x))
        z.sum().backward()
        self.check_close(w.grad, torch.zeros_like(w))
        self.check_close(x.grad, torch.zeros_like(x))
        self.check_close(op.coverage(self.session), torch.tensor([[1., 1., 0., 1., 1.]]))

    def test_patch_validation_and_budget(self):
        grid = Patches.resolve((3, 4), (2, 2))
        image = sample(3, 3, 4)
        estimate = grid.estimate(self.session, image)
        with Session(self.session.library, budget=Budget(staging_bytes=estimate.staging - 1)) as small:
            with self.assertRaises(ResourceError):
                grid.estimate(small, image)
        for fn in (lambda: grid.fold(self.session, sample(2, 6)),
                   lambda: grid.extract(self.session, image, weight=sample(2, 4)),
                   lambda: grid.extract(self.session, image, enabled=torch.ones(3, 2, dtype=torch.bool)),
                   lambda: grid.fold(self.session, sample(12, 6), normalization="mean", epsilon=.5),
                   lambda: grid.estimate(self.session, image, normalization="mean")):
            with self.assertRaises(ValueError):
                fn()

    def test_codec_roundtrips(self):
        image = sample(2, 3, 4, 5).to(self.device)
        for tied in (True, False):
            grid = Patches.resolve((4, 5), 2, padding=1, order="channel_sites")
            codec = PatchCodec(self.session, grid, 3, 16, tied=tied, bias=True, window="sine",
                               learnable=True, per_channel=True, device=self.device).identity_()
            codes = codec(image)
            self.check_close(codes.reconstruction, image)
            self.assertEqual(codes.tokens.shape, (2, 30, 16))
            self.assertEqual(codec.coverage().shape, (3, 4, 5))
            self.assertIn("width=16", repr(codec))
            codes.reconstruction.sum().backward(retain_graph=True)
            self.check_close(codec.taper.grad, torch.zeros_like(codec.taper.grad))
            self.assertIsNotNone(codec.analysis.weight.grad)
            if not tied:
                self.assertIsNotNone(codec.synthesis.weight.grad)

    def test_masked_compression(self):
        grid = Patches.resolve((5, 6), 2, order="tokens")
        codec = PatchCodec(self.session, grid, 2, 3, tied=True, bias=True)
        with self.assertRaises(ValueError):
            codec.identity_()
        mask = torch.rand(2, 4, 5) > .5
        x = sample(2, 2, 5, 6)
        codes = codec(x, enabled=mask)
        self.assertTrue(bool((codes.tokens[~mask.flatten(1)] == 0.).all()))
        self.assertEqual(codes.reconstruction.shape, x.shape)
        codes.reconstruction.mean().backward()
        self.assertIsNotNone(codec.output_bias.grad)
        self.assertIsNotNone(codec.analysis.bias.grad)


class Reductions(KernelCase):
    def test_index_transport_budget(self):
        x = torch.tensor([[[1., 3., 2., 4.]]])
        pool = Pooling("max", 2, return_indices=True)
        # 16 bytes of image, 24 of outputs, 24 of private kernel
        # staging and 16 in the host bridge's index conversion vector.
        cost = pool.estimate(self.session, x)
        self.assertEqual((cost.inputs, cost.outputs, cost.scratch), (16, 24, 40))
        self.assertEqual(cost.staging, 80)
        with Session(self.session.library, budget=Budget(staging_bytes=79)) as small:
            with self.assertRaises(ResourceError):
                pool(small, x)
            self.assertEqual(small.stats()["attempted"], 0)
        with Session(self.session.library, budget=Budget(staging_bytes=80)) as exact:
            result = pool(exact, x)
            self.assertEqual(result.indices.tolist(), [[[1, 3]]])
            self.assertEqual(exact.stats()["peak_staging"], 80)

    def test_standard_modules(self):
        for rank, classes in enumerate(zip((nn.MaxPool1d, nn.MaxPool2d, nn.MaxPool3d),
                                           (nn.AvgPool1d, nn.AvgPool2d, nn.AvgPool3d),
                                           (nn.AdaptiveAvgPool1d, nn.AdaptiveAvgPool2d, nn.AdaptiveAvgPool3d),
                                           (nn.AdaptiveMaxPool1d, nn.AdaptiveMaxPool2d,
                                            nn.AdaptiveMaxPool3d), strict=True), 1):
            maximum, average, adapt_mean, adapt_max = classes
            options = dict(kernel_size=3, stride=2, padding=1, ceil_mode=True)
            target = (3,) if rank == 1 else (None, *([3] * (rank - 1)))
            layers = [maximum(**options), average(**options), average(**options, count_include_pad=False),
                      adapt_mean(target), adapt_max(target)]
            if rank > 1:
                layers.append(average(**options, divisor_override=5))
            for layer in layers:
                with self.subTest(layer=repr(layer)):
                    op = PoolNd.from_module(self.session, layer)
                    self.compare(dict(input=sample(2, 3, *([6] * rank))), layer, op)

    def test_indices_and_ties(self):
        image = torch.tensor([[[1., 1., -1., 2., 2., 0.]]], requires_grad=True)
        x = image.to(self.device)
        for sign in (-1, 1):
            op = Pooling("max" if sign == 1 else "min", 3, stride=1, return_indices=True, indexed=True)
            expected, winners = F.max_pool1d(image * sign, 3, stride=1, return_indices=True)
            y = op(self.session, x)
            self.check_close(y.values * sign, expected)
            self.assertFalse(y.indices.requires_grad)
            self.same_data(y.indices, winners, index=1)
            y.indices.fill_(0)
            grad = torch.autograd.grad(y.values.sum(), x)[0]
            self.assertEqual(self.session.calls()[-1].footprint, op.estimate(self.session, x))
            self.check_close(grad, torch.autograd.grad(expected.sum() * sign, image)[0])

    def test_mask_and_preserve(self):
        image = sample(2, 3, 4, 5).to(memory_format=torch.channels_last)
        mask = torch.tensor([[[True, False], [False, True]], [[False, False], [True, True]]])
        layer = nn.AdaptiveMaxPool2d(2, return_indices=True)
        y, indices = PoolNd.from_module(self.session, layer)(image, enabled=mask)
        values, expected = layer(image)
        self.check_close(y, values * mask[:, None])
        torch.testing.assert_close(indices, expected.masked_fill(~mask[:, None], -1))
        self.assertTrue(y.is_contiguous(memory_format=torch.channels_last))

    def test_thermal(self):
        for mode in ("logmeanexp", "softmax"):
            for adaptive in (False, True):
                options = dict(output_size=(1, 1)) if adaptive else dict(kernel_size=(3, 4))
                op = Pooling(mode, **options)

                def reference(x, temperature):
                    t = temperature[None, :, None]
                    flat = x.flatten(2)
                    if mode == "softmax":
                        result = ((flat / t).softmax(-1) * flat).sum(-1)
                    else:
                        result = (flat / t).exp().mean(-1).log() * temperature
                    return result[:, :, None, None]

                values = dict(x=sample(2, 3, 3, 4), temperature=torch.tensor([.1, .7, 1.5], requires_grad=True))
                self.compare(values, reference, lambda **kw: op(self.session, **kw))

    def test_norms(self):
        for mode in ("sum", "lp", "rms"):
            op = Pooling(mode, 3, stride=2, padding=1, power=1.5 if mode == "lp" else None,
                         layout="channels_last", include_pad=mode == "rms")

            def reference(x):
                windows = F.unfold(x.movedim(-1, 1), 3, stride=2, padding=1).reshape(2, 3, 9, -1)
                if mode == "sum":
                    result = windows.sum(2)
                elif mode == "lp":
                    result = windows.norm(p=1.5, dim=2)
                else:
                    result = windows.square().mean(2).sqrt()
                return result.reshape(2, 3, 3, 2).movedim(1, -1)

            self.compare(dict(x=sample(2, 5, 4, 3)), reference, lambda **kw: op(self.session, **kw))

    def test_learnable_layer(self):
        layer = PoolNd(self.session, Pooling("softmax", 2, temperature=.4),
                       learnable_channels=3, device=self.device)
        self.check_close(layer.temperature, torch.full((3,), .4))
        x = sample(2, 3, 8).to(self.device)
        cost = layer.estimate(x)
        layer(x).sum().backward()
        self.assertIsNotNone(layer.log_temperature.grad)
        self.assertEqual(cost, self.session.calls()[-1].footprint)
        self.assertIn("learnable_channels=3", repr(layer))

    def test_bad_tensors(self):
        op = Pooling("softmax", 2)
        x = sample(2, 3, 4)
        with self.assertRaises(KernelError):
            op(self.session, x, temperature=torch.tensor([.1, .2, 0.]))
        for thunk in (lambda: op(self.session, x, temperature=sample(2)),
                      lambda: op(self.session, x, enabled=torch.ones(2, 3, 2, dtype=torch.bool)),
                      lambda: PoolNd.from_module(self.session, nn.Conv1d(3, 3, 1)),
                      lambda: PoolNd(self.session, Pooling("max", 2), learnable_channels=3)):
            with self.assertRaises(ValueError):
                thunk()
