# SPDX-License-Identifier: Apache-2.0
from collections import OrderedDict
import itertools
import unittest

import torch
from torch import nn
import torch.nn.functional as F

from conv_roundtrip import sample
from kernel_case import KernelCase
from resize_roundtrip import exercise
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.vision import (
    Bands, FeaturePyramid, MaxUnpoolNd, Pooling, Pyramid, Resize, ResizeNd, Scale, Unpool,
)


class Config(unittest.TestCase):
    def test_modes_and_ranks(self):
        for make in (lambda: Resize((3, 3), rank=3),
                     lambda: Resize(4, mode="nearest", antialias=True),
                     lambda: Resize(4, align_corners=True, antialias=True),
                     lambda: Resize(()), lambda: Scale(float("inf")),
                     lambda: Scale((1., .5), rank=1), lambda: Scale(0),
                     lambda: Scale(True), lambda: Scale((1.5, 2, 0)),
                     lambda: Unpool(3, collision="random"),
                     lambda: Pyramid(2, factor=1), lambda: Pyramid(0), lambda: Pyramid(1, factor=(1, 1))):
            with self.subTest(make=make), self.assertRaises(ValueError):
                make()

    def test_scale_resolution(self):
        self.assertEqual(Scale((.5, 1.5)).resolve(sample(1, 5, 7)).size, (2, 10))
        self.assertEqual(Scale(.5).resolve(sample(2, 1, 3, 4, 5)).size, (1, 2, 2))
        with self.assertRaises(ValueError):
            Scale(.25).resolve(sample(1, 3, 2))


class Resampling(KernelCase):
    def test_native_chain(self):
        self.assertLess(max(exercise(self.session)["errors"].values()), 3.e-6)

    def test_reference_interpolation(self):
        for rank, mode, aligned in itertools.product((1, 2, 3), ("nearest", "nearest-exact", "linear"),
                                                      (False, True)):
            if mode != "linear" and aligned:
                continue
            size = tuple((3, 6, 7)[:rank])
            shape = tuple((6, 5, 4)[:rank])
            op = Resize(size, mode, align_corners=aligned)
            name = mode if mode != "linear" else ("linear", "bilinear", "trilinear")[rank - 1]
            options = {"align_corners": aligned} if mode == "linear" else {}

            def reference(x):
                return F.interpolate(x, size, mode=name, **options)

            with self.subTest(mode=mode, rank=rank, align=aligned):
                self.compare(dict(x=sample(2, 3, *shape)), reference, lambda x: op(self.session, x))

    def test_cubic(self):
        for shape, size in (((7, 6), (3, 8)), ((4, 5), (7, 8)), ((4, 6), (1, 1))):
            for aligned in (False, True):
                op = Resize(size, "cubic", align_corners=aligned)

                def reference(x):
                    return F.interpolate(x, size, mode="bicubic", align_corners=aligned)

                self.compare(dict(x=sample(1, 2, *shape)), reference, lambda x: op(self.session, x))

    def test_antialias(self):
        for mode in ("linear", "cubic"):
            op = Resize((3, 4), mode, layout="channels_last", antialias=True)

            def reference(x, gain, bias, enabled):
                values = F.interpolate(x.movedim(-1, 1), op.size, mode="bi" + mode,
                                       align_corners=False, antialias=True)
                return (values.movedim(1, -1) * gain + bias) * enabled[..., None]

            values = dict(x=sample(2, 7, 5, 3), gain=sample(3), bias=sample(3),
                          enabled=torch.rand(2, 3, 4) > .2)
            self.compare(values, reference, lambda **kw: op(self.session, **kw))

    def test_lanczos(self):
        for antialias in (True, False):
            op = Resize((3, 4), "lanczos3", antialias=antialias)
            x = torch.ones(2, 5, 7, requires_grad=True)
            y = op(self.session, x)
            self.check_close(y, torch.ones(2, 3, 4))
            self.check_close(torch.autograd.grad(y.sum(), x)[0].sum(), y.detach().sum())
            identity = Resize((5, 7), "lanczos3", antialias=antialias)
            z = sample(2, 5, 7)
            self.check_close(identity(self.session, z), z)

    def test_resize_module(self):
        modules = (nn.Upsample((3, 6), mode="bicubic"), nn.UpsamplingBilinear2d(scale_factor=2),
                   nn.UpsamplingNearest2d(scale_factor=3),
                   nn.Upsample(scale_factor=(.75, .5), mode="bilinear", recompute_scale_factor=True))
        for layer in modules:
            op = ResizeNd.from_module(self.session, layer)
            x = sample(2, 3, 4, 6)
            self.check_close(op(x), layer(x))
        with self.assertRaises(ValueError):
            ResizeNd.from_module(self.session, nn.Upsample(scale_factor=1.5, mode="nearest"))
        x = sample(2, 3, 7).half().to(self.device)
        learned = ResizeNd(self.session, Scale(2.), channels=3, device=self.device)
        y = learned(x)
        self.assertEqual(y.dtype, x.dtype)
        y.sum().backward()
        self.assertEqual(self.session.calls()[-1].footprint, learned.estimate(x))
        self.check_close(learned.bias.grad, torch.full((3,), 28.))
        self.assertIn("channels=3", repr(learned))

    def test_shape_and_update_checks(self):
        x = sample(1, 3, 5, 7)
        resize = Resize((3, 4))
        with self.assertRaises(ValueError):
            resize(self.session, x, bias=sample(2))
        with self.assertRaises(ValueError):
            resize(self.session, x, enabled=torch.ones(1, 5, 7, dtype=torch.bool))
        gain = sample(3)
        y = resize(self.session, x, gain=gain)
        with torch.no_grad():
            gain.zero_()
        with self.assertRaises(RuntimeError):
            y.sum().backward()


class Scatter(KernelCase):
    def test_collisions(self):
        for name, winner in (("first", 0), ("last", 2), ("max", 1), ("sum", None), ("mean", None)):
            x = torch.tensor([[[1., 3., 3., 1., -7.]]], requires_grad=True)
            indices = torch.tensor([[[2, 2, 2, -1, 0]]])
            enabled = torch.tensor([[True, True, True, True, False]])
            op = Unpool(4, name)

            def reference(x, fill):
                if winner is None:
                    center = x[..., :3].sum(-1) / (3 if name == "mean" else 1)
                else:
                    center = x[..., winner]
                placeholder = fill[None]
                return torch.stack((placeholder, placeholder, center, placeholder), -1)

            def run(x, fill):
                return op(self.session, x, indices.to(self.device), fill=fill, enabled=enabled.to(self.device))

            self.compare(dict(x=x, fill=sample(1)), reference, run)

    def test_reject_and_restore(self):
        op = Unpool((2, 2), collision="reject")
        x = sample(1, 2, 1, 2)
        for pair in ((2, 2), (-2, 1), (3, 4)):
            indices = torch.tensor(pair).expand_as(x)
            with self.assertRaises(KernelError):
                op(self.session, x, indices)
        result = op(self.session, x, torch.tensor([1, 3]).expand_as(x))
        self.check_close(result[..., 1], x.squeeze(2))
        with self.assertRaises(ValueError):
            op(self.session, x, torch.ones_like(x))

    def test_unpool_modules(self):
        for rank, cls in enumerate((nn.MaxUnpool1d, nn.MaxUnpool2d, nn.MaxUnpool3d), 1):
            layer = cls(2)
            restored = MaxUnpoolNd.from_module(self.session, layer)
            x = sample(2, 3, *([5] * rank))
            pooled = Pooling("max", 2, return_indices=True)(self.session, x)
            output = restored(*pooled, output_size=x.shape)
            self.check_close(output, layer(*pooled, output_size=x.shape))
            self.assertIn("collision=reject", repr(restored))
            with self.assertRaises(ValueError):
                restored(*pooled, output_size=(6,) * rank)

    def test_index_transport(self):
        x = torch.ones(1, 1, 3)
        sites = torch.tensor([[[0, 2, 1]]])
        op = Unpool((4,))
        cost = op.estimate(self.session, x, sites)
        self.assertEqual(cost.inputs, 36)
        self.assertGreaterEqual(cost.scratch, cost.outputs + 24)
        with Session(self.session.library, budget=Budget(staging_bytes=cost.staging - 1)) as small:
            with self.assertRaises(ResourceError):
                op(small, x, sites)
        x.requires_grad_()
        y = op(self.session, x, sites)
        sites.add_(1)
        with self.assertRaises(RuntimeError):
            y.sum().backward()


class Multiscale(KernelCase):
    def test_roundtrip(self):
        grid = Pyramid(3, factor=(2, 1, 2), reduction="cubic")
        x = sample(2, 9, 4, 7).to(self.device)
        self.assertEqual(grid.shapes(x), ((9, 4, 7), (5, 4, 4), (3, 4, 2), (2, 4, 1)))
        bands = grid.decompose(self.session, x)
        self.assertIsInstance(bands, Bands)
        y = grid.reconstruct(self.session, bands)
        self.check_close(y, x)
        self.check_close(torch.autograd.grad(y.sum(), x)[0], torch.ones_like(x))
        self.assertFalse(bands.detach().coarse.requires_grad)
        filtered = bands.map(lambda i, t: t if i == grid.levels else t * 0.)
        self.assertEqual(grid.reconstruct(self.session, filtered).shape, x.shape)
        invalid = Bands(bands.details, x)
        with self.assertRaises(ValueError):
            grid.reconstruct(self.session, invalid)

    def test_blend(self):
        op = Pyramid(2, layout="channels_last")
        x, y = sample(2, 6, 5, 3), sample(2, 6, 5, 3)
        mask = torch.full((2, 6, 5, 1), .4, requires_grad=True)
        result = op.blend(self.session, x, y, mask)
        self.check_close(result, .4 * x + .6 * y)
        result.sum().backward()
        self.check_close(x.grad, torch.full_like(x, .4))
        self.check_close(y.grad, torch.full_like(y, .6))
        self.assertTrue(mask.grad.isfinite().all())
        with self.assertRaises(ValueError):
            op.blend(self.session, x, y, sample(2, 6, 5, 2))

    def test_blend_endpoints(self):
        op = Pyramid(1)
        for a, b in ((1., 2. ** 30), (-2.e38, 2.e38)):
            left = torch.full((1, 1, 2), a, requires_grad=True)
            right = torch.full_like(left, b, requires_grad=True)
            for q in (0., 1.):
                mask = torch.full_like(left, q)
                result = op.blend(self.session, left, right, mask)
                torch.testing.assert_close(result, left if q else right, rtol=0, atol=0)
                dx, dy = torch.autograd.grad(result.sum(), (left, right))
                self.check_close(dx, mask)
                self.check_close(dy, 1. - mask)

    def test_feature_pyramid(self):
        layer = FeaturePyramid(self.session, {"c1": 2, "c2": 3}, 4, extra_levels=1, activation="relu")
        images = OrderedDict(c1=sample(1, 2, 7, 5), c2=sample(1, 3, 4, 3))

        def direct(conv, x):
            return F.conv2d(x, conv.weight, conv.bias, stride=conv.spec.stride, padding=conv.spec.padding)

        fine, small = images.values()
        large = direct(layer.lateral[1], small)
        high = torch.relu(direct(layer.smooth[1], large))
        residual = F.interpolate(large, (7, 5), mode="nearest")
        low = torch.relu(direct(layer.smooth[0], direct(layer.lateral[0], fine) + residual))
        extra = torch.relu(direct(layer.extra[0], high))
        targets = low, high, extra
        actual = layer(images)
        self.assertEqual(tuple(actual), ("c1", "c2", "extra1"))
        leaves = (*images.values(), *layer.parameters())
        for a, b in zip(actual.values(), targets, strict=True):
            self.check_close(a, b)
        seed = tuple(torch.randn_like(t) for t in targets)
        grads = torch.autograd.grad(tuple(actual.values()), leaves, seed)
        ref = torch.autograd.grad(targets, leaves, seed)
        for a, b in zip(grads, ref, strict=True):
            self.check_close(a, b)

    def test_bad_level_order(self):
        layer = FeaturePyramid(self.session, {"a": 3, "b": 2}, 1)
        with self.assertRaises(ValueError):
            layer({"b": sample(1, 2, 4, 4), "a": sample(1, 3, 5, 6)})
        with self.assertRaises(ValueError):
            layer({"a": sample(1, 3, 4, 5), "b": sample(1, 2, 7, 6)})
        with self.assertRaises(ValueError):
            Pyramid(2).decompose(self.session, sample(1, 2, 1, 1))
        self.assertEqual(self.session.stats()["attempted"], 0)
