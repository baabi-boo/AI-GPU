# SPDX-License-Identifier: Apache-2.0
"""Region pooling, grouped offsets and multiscale feature assignment."""

from dataclasses import replace
import itertools
import unittest

import torch

from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.vision import FeaturePyramid
from aigpu_torch.vision.region_pyramid import PyramidROI, RegionAssignment
from aigpu_torch.vision.roi import ROI, RegionPool, pack_boxes
from conv_roundtrip import sample
from kernel_case import KernelCase, LIBRARY
from roi_roundtrip import exercise, golden


class Options(unittest.TestCase):
    def test_constraints(self):
        for size, params in (
            ((), {}), ((2,), dict(rotated=True)), ((2, 3), dict(mode="max")),
            ((2, 3), dict(degrees=True)), ((2, 3), dict(clockwise=True)),
            ((2, 3), dict(aligned=1)), ((2, 3), dict(scale=(1., 0.))),
            ((2, 3), dict(boundary="border")), ((2, 3), dict(samples=(2, 4), sample_limit=7)),
            ((2,), dict(samples=-1)), ((2,), dict(offset_scale=0.)), ((1,), dict(groups=False)),
            ((1,), dict(mode="pool", samples=1)), ((1,), dict(mode="pool", indexed=True)),
            ((2,), dict(mode="pool_mean", aligned=True)), ((2,), dict(mode="pool", sample_limit=1)),
            ((2, 2), dict(mode="pool_mean", rotated=True)), ((1,), dict(mode="pool", boundary="zeros")),
        ):
            with self.subTest(size=size, params=params), self.assertRaises(ValueError):
                ROI(size, **params)

    def test_assignment(self):
        a = RegionAssignment(("a", "b"), ((1,), (0, 2)), (1, 0, 2))
        self.assertEqual(a.labels(), ("b", "a", "b"))
        for args in ((("a", "a"), ((1,), (0, 2)), a.restore),
                     (a.names, ((1,), (0, 1)), a.restore),
                     (a.names, ((1,), (2, 0)), a.restore),
                     (a.names, ((1,), (0, 2)), (1, 1, 1))):
            with self.assertRaises(ValueError):
                RegionAssignment(*args)
        with self.assertRaises(ValueError):
            a.combine({"a": torch.randn(1, 2)})
        with self.assertRaises(ValueError):
            a.split(torch.randn(4, 1))


class Regions(KernelCase):
    def test_native(self):
        self.assertLess(max(exercise(self.session, self.device)["errors"].values()), 2.e-6)

    def test_box_lists(self):
        left = torch.tensor([[0., .3, 3., 2.]], dtype=torch.float16, device=self.device,
                            requires_grad=True)
        right = torch.tensor([[.25, 1., 2., 2.5], [1., 1., 1.5, 2.]], device=self.device,
                             requires_grad=True)
        boxes = [left, torch.empty(0, 4, device=self.device), right]
        joined = pack_boxes(boxes)
        self.assertEqual(joined[:, 0].cpu().tolist(), [0., 2., 2.])
        self.assertEqual(joined.dtype, torch.float32)
        model = RegionPool(self.session, ROI((2, 3), aligned=True))
        x = sample(3, 2, 3, 4).to(self.device).detach().requires_grad_()
        pooled = model(x, boxes)
        pooled.sum().backward()
        self.assertFalse(bool(x.grad[1].cpu().count_nonzero()))
        self.assertIsNotNone(left.grad)
        self.assertGreater(float(right.grad.cpu().abs().sum()), 0.)
        self.assertEqual(model.estimate(x, boxes), self.session.calls()[-1].footprint)
        self.assertIn("aligned", repr(model))
        for invalid in ([], [torch.empty(0, 2)], [torch.empty(1, 3)], [torch.empty(4)],
                        [torch.zeros(1, 2), torch.zeros(1, 4)], [torch.empty(1, 2, dtype=torch.long)]):
            with self.assertRaises(ValueError):
                pack_boxes(invalid)

    def test_right_derivative(self):
        x = torch.tensor([[[0., 0., 0., 1.]]])
        for samples, table in itertools.product((0, 3), (False, True)):
            spec = ROI((1,), samples=samples, sample_limit=3, aligned=True, indexed=table)
            box = torch.tensor([[0., 0., 3.]], requires_grad=True)
            value = spec(self.session, x, box)
            (3. * value.sum()).backward()
            self.check_close(box.grad, torch.tensor([[0., 1 / 6, 5 / 6]]))

    def test_rotations_and_alignment(self):
        x = sample(2, 4, 3, 5)
        for rotation, maximum, table in itertools.product((None, "radians", "degrees"), (True, False),
                                                          (True, False)):
            spec = ROI((2, 2), mode="align_max" if maximum else "align", groups=2,
                       rotated=rotation is not None, degrees=rotation == "degrees",
                       samples=(2, 3), scale=(.77, .8), aligned=True, indexed=table,
                       clockwise=rotation == "degrees", sigmoid=not maximum,
                       boundary="zeros" if maximum else "replicate", offset_scale=.2)
            if rotation:
                boxes = torch.tensor([[0., 1.8, 1.6, 3., 1.9, .31], [1., 2.4, 2.1, 2.2, 3.4, -.3]])
                if spec.degrees:
                    boxes[:, -1] *= 45.
            else:
                boxes = torch.tensor([[0., .2, .5, 3.4, 3.2], [1., .7, .3, 4.7, 3.2]])
            inputs = dict(x=x, boxes=boxes.requires_grad_(), offset=sample(2, 2, 2, 2, 2),
                          weight=sample(2, 2, 2, 2))

            def oracle(**args):
                return golden(spec, **{key: value.double() for key, value in args.items()}).float()

            with self.subTest(policy=spec):
                self.compare(inputs, oracle, lambda **args: spec(self.session, **args))

    def test_pool_quantization(self):
        x = torch.arange(10.).reshape(1, 1, 2, 5).requires_grad_()
        box = torch.tensor([[0., .5, 0., 3.49, 1.]])
        for mode, values in (("pool", [7., 8.]), ("pool_mean", [4., 5.])):
            op = ROI((1, 2), mode=mode)
            y = op(self.session, x, box)
            self.assertEqual(y.flatten().tolist(), values)
            grad, = torch.autograd.grad(y.sum(), (x,))
            self.assertEqual(grad.sum().item(), 2.)
            with self.assertRaises(ValueError):
                op(self.session, x, box.clone().requires_grad_())
            with self.assertRaises(ValueError):
                op(self.session, x, box, offset=sample(1, 1, 2, 1, 2))
            with self.assertRaises(ValueError):
                op.estimate(self.session, x, box, gradients=("boxes",))

    def test_sensitive_volumes(self):
        x = torch.arange(16.).reshape(1, 16, 1, 1, 1).expand(1, 16, 2, 2, 2).requires_grad_()
        boxes = torch.tensor([[0., 0., 0., 0., 2., 2., 2.], [-1.] * 7], requires_grad=True)
        enabled = torch.tensor([True, False])
        weight = torch.ones(2, 2, 2, 2, 2, requires_grad=True)
        spec = ROI((2, 2, 2), position_sensitive=True, groups=2, aligned=True, samples=1)
        out = spec(self.session, x, boxes, weight=weight, enabled=enabled)
        self.assertEqual(out[0].flatten().tolist(), list(range(16)))
        self.assertEqual(out[1].count_nonzero(), 0)
        out.sum().backward()
        self.assertTrue(torch.equal(weight.grad, out.detach()))
        self.assertEqual(boxes.grad[1].count_nonzero(), 0)
        self.assertEqual(x.grad.sum().item(), 16.)
        cl = x.detach().contiguous(memory_format=torch.channels_last_3d)
        other = spec(self.session, cl, boxes, weight=weight, enabled=enabled)
        self.assertTrue(other.is_contiguous(memory_format=torch.channels_last_3d))
        self.check_close(other, out)
        last = replace(spec, layout="channels_last")
        self.check_close(last(self.session, x.movedim(1, -1), boxes, enabled=enabled), out.movedim(1, -1))

    def test_limits(self):
        x = sample(1, 3, 5)
        boxes = torch.tensor([[0., 0., 5.]])
        spec = ROI((2,), sample_limit=3, indexed=True)
        forward = spec.estimate(self.session, x, boxes, gradients=())
        with Session(LIBRARY, budget=Budget(staging_bytes=forward.staging - 1)) as small:
            with self.assertRaises(ResourceError):
                spec(small, x, boxes)
            self.assertFalse(small.calls())
        for malformed in ([[.5, 0., 5.]], [[1., 0., 5.]], [[0., 4., 2.]], [[0., 0., 7.]]):
            with self.assertRaises(KernelError):
                spec(self.session, x, torch.tensor(malformed))
        for bad in (lambda: spec(self.session, x, boxes, enabled=torch.tensor([2], dtype=torch.uint8)),
                    lambda: spec(self.session, x, boxes, weight=sample(1, 2)),
                    lambda: spec(self.session, x[0], boxes),
                    lambda: spec(self.session, x, []),
                    lambda: replace(spec, groups=2)(self.session, x, boxes),
                    lambda: replace(spec, sigmoid=True)(self.session, x, boxes),
                    lambda: replace(spec, position_sensitive=True)(self.session, x, boxes)):
            with self.assertRaises(ValueError):
                bad()


class Multiple(KernelCase):
    def test_rounded_threshold(self):
        for rank in (1, 2, 3):
            spec = ROI((1,) * rank, samples=1, aligned=True)
            block = PyramidROI(self.session, spec, dict(fine=0, coarse=1),
                               canonical_size=1., canonical_level=1)
            boxes = torch.tensor([[0., start, *([0.] * (rank - 1)), *([1.] * rank)]
                                  for start in (2. ** -60, 0., -(2. ** -60))])
            self.assertEqual(block.assign(boxes).labels(), ("fine", "coarse", "coarse"))

    def test_levels(self):
        spec = ROI((2, 2), samples=2, aligned=True)
        block = PyramidROI(self.session, spec, dict(fine=0, mid=1, coarse=2),
                           canonical_size=4., canonical_level=1)
        boxes = torch.tensor([[0., 0., 0., 8., 8.], [1., 0., 0., 4., 4.], [1., 1., 1., 4., 4.],
                              [0., 2., 2., 6., 6.]], device=self.device, requires_grad=True)
        data = {name: sample(2, 2, *([8 >> level] * 2)).to(self.device).detach().requires_grad_()
                for level, name in enumerate(block.names)}
        weight = sample(4, 1, 2, 2).to(self.device).detach().requires_grad_()
        route, budgets = block.estimate(data, boxes, weight=weight)
        self.assertEqual(route.labels(), ("coarse", "mid", "fine", "mid"))
        self.assertEqual(route.counts, dict(fine=1, mid=2, coarse=1))
        self.assertEqual(tuple(budgets), block.names)
        self.assertTrue(torch.equal(route.combine(route.split(boxes)), boxes))
        actual = block(data, boxes, weight=weight)
        expected = []
        for i, label in enumerate(route.labels()):
            op = block.policies[block.names.index(label)]
            expected.append(op(self.session, data[label], boxes[i:i+1], weight=weight[i:i+1]))
        joined = torch.cat(expected)
        self.check_close(actual, joined)
        grad = torch.randn_like(joined)
        inputs = (boxes, weight, *data.values())
        left = torch.autograd.grad(actual, inputs, grad)
        right = torch.autograd.grad(joined, inputs, grad)
        for a, b in zip(left, right, strict=True):
            self.check_close(a, b)

    def test_unused_and_disabled(self):
        spec = ROI((2,), samples=1, aligned=True)
        block = PyramidROI(self.session, spec, dict(a=0, b=2))
        x = sample(1, 2, 4)
        y = torch.full((1, 2, 1), torch.nan, requires_grad=True)
        boxes = torch.tensor([[0., 0., 4.], [-1., -1., -1.]], requires_grad=True)
        enabled = torch.tensor([True, False])
        features = dict(a=x, b=y)
        out = block(features, boxes, enabled=enabled)
        self.assertEqual(self.session.stats()["completed"], 1)
        self.assertTrue(bool(out.isfinite().all()))
        out.sum().backward()
        self.assertEqual(y.grad.count_nonzero(), 0)
        self.assertEqual(boxes.grad[1].count_nonzero(), 0)
        with self.assertRaises(ValueError):
            block(features, boxes)
        with self.assertRaises(ValueError):
            block({"a": x}, boxes, enabled=enabled)
        self.assertIn("canonical_level", repr(block))

    def test_backbone(self):
        pyramid = FeaturePyramid(self.session, {"c1": 2, "c2": 4}, 3, extra_levels=1)
        source = dict(c1=sample(1, 2, 8, 8), c2=sample(1, 4, 4, 4))
        features = pyramid(source)
        spec = ROI((1, 1), rotated=True, aligned=True, samples=2)
        head = PyramidROI(self.session, spec, dict(c1=0, c2=1, extra1=2), canonical_size=2., canonical_level=0)
        boxes = [torch.tensor([[4., 4., 2., 2., .2], [3., 3., 6., 7., .3], [4., 4., 8., 8., -.4]],
                              requires_grad=True)]
        output = head(features, boxes)
        self.assertEqual(output.shape, (3, 3, 1, 1))
        output.square().mean().backward()
        for value in (*source.values(), *pyramid.parameters(), *boxes):
            self.assertIsNotNone(value.grad)
            self.assertTrue(bool(value.grad.isfinite().all()))
