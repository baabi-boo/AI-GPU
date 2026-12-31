# SPDX-License-Identifier: Apache-2.0
"""Deformable B2 convolution geometry, learned fields and gradients."""

from dataclasses import replace
from itertools import product

import torch
from torch import nn

from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.vision import (
    DeformConv, DeformConvNd, DeformFields, DeformPredictor, Window,
)
from conv_roundtrip import sample
from deform_roundtrip import exercise, golden
from device_case import DeviceCase
from kernel_case import KernelCase, LIBRARY


class Coordinates(DeviceCase):
    def test_invalid(self):
        for params in (dict(stride=0), dict(groups=True), dict(offset_groups=0), dict(modulation="exp"),
                       dict(indexed=1), dict(shared="yes"), dict(offset_scale=-1),
                       dict(offset_scale=0.), dict(padding="bad"), dict(boundary="reflection")):
            with self.subTest(options=params), self.assertRaises(ValueError):
                DeformConv(**params)
        with self.assertRaises(ValueError):
            DeformFields(Window.resolve((4,), 1, transpose=True), 2, 2)
        with self.assertRaises(ValueError):
            DeformConv().fields(torch.zeros(1, 3, 4, 4), ())

    def test_conversion(self):
        spec = DeformConv(stride=(2, 1), padding=((1, 2), (2, 0)), dilation=(1, 2),
                          offset_scale=.5, offset_groups=2)
        fields = spec.fields(sample(2, 4, 5, 7), (2, 2))
        self.assertEqual(fields.offset_shape, (2, 16, 4, 7))
        self.assertEqual(fields.mask_shape, (2, 8, 4, 7))
        origin = fields.nominal()
        self.assertEqual(tuple(origin.shape), (4, 2, 4, 7))
        self.assertEqual(origin[:, :, 0, 0].tolist(), [[-1., -2.], [-1., 0.], [0., -2.], [0., 0.]])
        self.assertEqual(origin[-1, :, 2, 4].tolist(), [4., 4.])
        pred = sample(2, 4, 7, 24)
        offset, mask = fields.split(pred, last=True)
        self.assertEqual(mask.shape, fields.mask_shape)
        self.assertEqual(offset.shape, fields.offset_shape)
        vectors = fields.unpack(offset)
        self.assertTrue(torch.equal(fields.pack(vectors), offset))
        recovered = fields.from_locations(fields.locations(offset))
        torch.testing.assert_close(recovered, offset)
        recovered.sum().backward()
        self.assertTrue(torch.equal(pred.grad[..., :16], torch.ones_like(offset.movedim(1, -1))))
        self.assertFalse(bool(pred.grad[..., 16:].count_nonzero()))

    def test_cartesian_flow(self):
        for rank in (1, 2, 3):
            shape = (2,) * rank
            field = DeformFields(Window.resolve(shape, 2, padding="same"), 3, None, 2.)
            flow = torch.arange(1, rank + 1, dtype=torch.float32).expand(*shape, rank).requires_grad_()
            packed = field.displace(flow)
            vectors = field.unpack(packed)
            for index in range(rank):
                self.assertTrue(bool((vectors[:, :, index] == (rank - index) * .5).all()))
            field.locations(packed).sum().backward()
            self.assertTrue(bool((flow.grad == field.groups * field.window.taps).all()))
            with self.assertRaises(ValueError):
                field.displace(flow.unsqueeze(0))
            with self.assertRaises(ValueError):
                field.pack(packed)

    def test_large_origin_cancellation(self):
        edge = 1 << 24
        first = DeformFields(Window.resolve((2,), 1, stride=edge + 1, padding=((edge, 0),)), 1, None)
        other = DeformFields(Window.resolve((1,), 1, stride=edge + 2, padding=((edge + 1, 0),)), 1, None)
        for device in ("cpu", "aigpu:1"):
            self.assertEqual(first.nominal(device=device).cpu().tolist(), [[[-float(edge), 1.]]])
            offset = torch.full((1, 1), float(edge), device=device, requires_grad=True)
            target = other.locations(offset)
            self.assertEqual(target.item(), -1.)
            self.assertEqual(other.from_locations(target).item(), float(edge))
            other.from_locations(target).sum().backward()
            self.assertEqual(offset.grad.item(), 1.)
            same = torch.full_like(target, -float(edge))
            self.assertEqual(other.from_locations(same).item(), 1.)


class Sampling(KernelCase):
    def test_roundtrip(self):
        self.assertLess(max(exercise(self.session, self.device)["errors"].values()), 3.e-6)

    def test_variants(self):
        for rank, mode, shared in product((1, 2, 3), ("raw", "sigmoid", "softmax"), (False, True)):
            with self.subTest(rank=rank, mode=mode, shared=shared):
                spec = DeformConv(modulation=mode, stride=2, padding="same_lower", groups=3,
                                  offset_groups=2, offset_scale=.6, shared=shared, indexed=shared,
                                  lowered=mode != "raw", boundary="replicate" if mode == "raw" else "zeros")
                kernel = (2,) * rank
                x = sample(2, 6, *([3] * rank))
                fields = spec.fields(x, kernel)
                inputs = dict(x=x, offset=sample(*fields.offset_shape), weight=sample(6, 2, *kernel),
                              bias=sample(6), mask=sample(*fields.mask_shape),
                              enabled=torch.rand(2, *fields.window.target) > .3)

                def reference(**inputs):
                    return golden(spec, **{k: v.double() if v.is_floating_point() else v
                                          for k, v in inputs.items()}).float()

                self.compare(inputs, reference, lambda **kwargs: spec(self.session, **kwargs))

    def test_nominal_knots(self):
        # At the right border the zero-extended segment goes from 8 to 0.
        x = torch.tensor([[2., 3., 8.]])
        w = torch.ones(1, 1, 1)
        for boundary, slope in (("zeros", -8), ("replicate", 0), ("reflect", -5), ("circular", -6)):
            offset = torch.zeros(1, 3, requires_grad=True)
            y = DeformConv(boundary=boundary)(self.session, x, offset, w)
            self.check_close(y, x)
            y.sum().backward()
            self.check_close(offset.grad, torch.tensor([[1., 5., float(slope)]]))

    def test_channel_orders(self):
        x = sample(2, 4, 5, 3)
        weight = sample(3, 4, 2, 2)
        spec = DeformConv(padding="same")
        offset = sample(2, 8, 5, 3)
        normal = spec(self.session, x, offset, weight)
        packed = x.contiguous(memory_format=torch.channels_last)
        alternate = spec(self.session, packed, offset, weight)
        self.assertTrue(alternate.is_contiguous(memory_format=torch.channels_last))
        last = replace(spec, layout="channels_last")(self.session, x.movedim(1, -1), offset, weight)
        self.assertTrue(torch.equal(normal, alternate))
        self.assertTrue(torch.equal(normal, last.movedim(-1, 1)))
        for tensor in (x, offset, weight):
            expected = torch.autograd.grad(normal.sum(), tensor, retain_graph=True)[0]
            actual = torch.autograd.grad(last.sum(), tensor, retain_graph=True)[0]
            self.assertTrue(torch.equal(expected, actual))

    def test_schedule_replay(self):
        x = sample(2, 2, 3)
        weight = sample(4, 1, 2)
        offset = sample(2, 2, 2)
        mask = sample(2, 2, 2)
        data = (x, offset, weight, mask)
        outputs = []
        for index, lower in product((False, True), repeat=2):
            spec = DeformConv(indexed=index, lowered=lower, groups=2, modulation="softmax")
            estimate = spec.estimate(self.session, x, offset, weight, mask=mask)
            result = spec(self.session, x, offset, weight, mask=mask)
            grads = torch.autograd.grad(result.sum(), data)
            self.assertEqual(estimate, self.session.calls()[-1].footprint)
            outputs.append((result, *grads))
        for variant in outputs[1:]:
            for left, right in zip(outputs[0], variant, strict=True):
                self.assertTrue(torch.equal(left, right))

    def test_selective_workspace(self):
        spec = DeformConv(modulation="softmax", shared=True, indexed=True)
        args = (sample(2, 2, 4), sample(2, 3), sample(3, 2, 2))
        mask = sample(2, 3)
        forward = spec.estimate(self.session, *args, mask=mask, gradients=())
        partial = spec.estimate(self.session, *args, mask=mask, gradients=("weight",))
        full = spec.estimate(self.session, *args, mask=mask)
        self.assertLess(forward.staging, partial.staging)
        self.assertLess(partial.staging, full.staging)
        with Session(LIBRARY, budget=Budget(staging_bytes=forward.staging - 1)) as small:
            with self.assertRaises(ResourceError):
                spec(small, *args, mask=mask)
            self.assertFalse(small.calls())
        with self.assertRaises(ValueError):
            spec.estimate(self.session, *args, mask=mask, gradients=("bias",))
        with self.assertRaises(ValueError):
            spec(self.session, *args)

    def test_reject(self):
        x, offset, weight = sample(2, 4, 3), sample(2, 2, 2), sample(3, 4, 2)
        op = DeformConv()
        for bad in (lambda: op(self.session, x, offset, weight, enabled=torch.zeros(2, 2)),
                    lambda: op(self.session, x, offset, weight, mask=sample(2, 2)),
                    lambda: op(self.session, x, offset, weight, bias=sample(2)),
                    lambda: op(self.session, x, offset.double(), weight),
                    lambda: op(self.session, x, offset[0], weight),
                    lambda: replace(op, shared=True)(self.session, x, offset, weight),
                    lambda: replace(op, offset_groups=3)(self.session, x, offset, weight)):
            with self.assertRaises(ValueError):
                bad()
        self.assertFalse(self.session.calls())
        with self.assertRaises(KernelError):
            op(self.session, x, offset.detach().fill_(torch.nan), weight)
        self.assertIsNone(weight.grad)


class Layers(KernelCase):
    def test_adapt(self):
        base = nn.Conv2d(4, 6, (3, 2), groups=2, padding=1).eval()
        rng = torch.get_rng_state()
        layer = DeformConvNd.from_module(self.session, base, share=True, offset_groups=4)
        self.assertIs(layer.weight, base.weight)
        self.assertTrue(torch.equal(rng, torch.get_rng_state()))
        x = sample(4, 4, 5)
        offset = torch.zeros(layer.fields(x).offset_shape)
        self.assertFalse(layer.training)
        self.check_close(layer(x, offset), base(x))
        self.check_close(layer.regular(x), base(x))
        self.assertEqual(layer.estimate(x, offset, gradients=()),
                         layer.spec.estimate(self.session, x, offset, layer.weight, layer.bias, gradients=()))
        self.assertIn("offset_groups", repr(layer))

    def test_predictor(self):
        for last, modulated in product((True, False), repeat=2):
            spec = DeformConv(layout="channels_last" if last else "preserve", padding="same",
                              groups=2, offset_groups=2, offset_scale=.5)
            layer = DeformConvNd(self.session, 2, 4, (3, 3), spec=spec, device=self.device)
            block = DeformPredictor(layer, limit=.6, modulated=modulated)
            x = sample(2, 3, 5, 2) if last else sample(2, 2, 3, 5)
            x = x.detach().to(self.device).requires_grad_()
            actual = block(x)
            expected = layer.regular(x)
            self.check_close(actual, expected)
            actual.square().sum().backward()
            for param in block.parameters():
                self.assertGreater(param.grad.cpu().abs().sum().item(), 0.)
            with torch.no_grad():
                block.projection.bias.fill_(100.)
            self.assertLessEqual(float(block.predict(x).offset.detach().max().cpu()) * .5, .60001)
            block.reset_prediction()
            self.check_close(block(x), expected)

    def test_guide(self):
        layer = DeformConvNd(self.session, 2, 2, 2, rank=1, spec=DeformConv(modulation="sigmoid"))
        block = DeformPredictor(layer, guide_channels=4)
        features = sample(2, 6)
        guide = sample(4, 6)
        with torch.no_grad():
            block.projection.weight.fill_(.02)
        result = block(features, guide)
        result.sum().backward()
        self.assertIsNotNone(guide.grad)
        self.assertGreater(guide.grad.abs().sum().item(), 0.)
        for invalid in (sample(2, 6), sample(4, 7), sample(1, 4, 6)):
            with self.assertRaises(ValueError):
                block(features, invalid)
        with self.assertRaises(ValueError):
            DeformPredictor(layer, modulated=False)
        with self.assertRaises(ValueError):
            DeformPredictor(layer, limit=0.)
        with self.assertRaises(ValueError):
            DeformPredictor(DeformConvNd(self.session, 2, 2, (2,), spec=DeformConv(shared=True)))
