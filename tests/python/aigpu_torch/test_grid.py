# SPDX-License-Identifier: Apache-2.0
import itertools
import math
import unittest

import torch
import torch.nn.functional as F

from conv_roundtrip import sample
from grid_roundtrip import exercise
from kernel_case import KernelCase
from aigpu_torch.vision.coordinates import Coordinates, affine_2d, compose, identity
from aigpu_torch.vision.flow import Flow
from aigpu_torch.vision.grid import AffineGrid, GridSample
from aigpu_torch.vision.warp import Jitter, Warp


class Frames(unittest.TestCase):
    def test_lattice(self):
        for size in ((7,), (5, 4), (3, 5, 4)):
            for corners in (False, True):
                source = Coordinates(size, corners)
                grid = source.centers()
                pixels = source.centers(normalized=False)
                torch.testing.assert_close(source.pixels(grid), pixels)
                torch.testing.assert_close(source.normalize(pixels), grid)
                target = Coordinates(size, not corners)
                torch.testing.assert_close(source.convert(grid, target), target.centers())
                matrix = sample(2, len(size), len(size) + 1)
                result = source.pixel_matrix(source.normalize_matrix(matrix, target), target)
                torch.testing.assert_close(result, matrix)
                result.sum().backward()
                torch.testing.assert_close(matrix.grad, torch.ones_like(matrix))

    def test_matrix_convention(self):
        a = torch.tensor([[2., 1., 3.], [-1., 2., 5.]])
        b = torch.tensor([[1., 0., 2.], [0., 1., 4.]])
        expected = torch.tensor([[2., 1., 11.], [-1., 2., 11.]])
        for first, second in ((a, b), (a.expand(2, 2, 3), b),
                              (a, b.expand(2, 2, 3)), (a.expand(2, 2, 3), b.expand(2, 2, 3))):
            actual = compose(first, second)
            torch.testing.assert_close(actual, expected.expand_as(actual))
        src = Coordinates((5, 7))
        dst = Coordinates((3, 4))
        normalized = src.normalize_matrix(a, dst)
        pixels = dst.centers(normalized=False)
        grid = dst.centers()
        predicted = src.pixels(grid @ normalized[:, :2].T + normalized[:, -1])
        torch.testing.assert_close(predicted, pixels @ a[:, :2].T + a[:, -1])

    def test_angle_and_pivot(self):
        pivot = torch.tensor([2., 1.])
        angle = torch.tensor([0., math.pi * .5], requires_grad=True)
        matrix = affine_2d(angle, center=pivot)
        torch.testing.assert_close(matrix[0], identity(2))
        torch.testing.assert_close(matrix[1], torch.tensor([[0., -1., 3.], [1., 0., -1.]]))
        result = matrix[:, 1, 0].sum()
        result.backward()
        torch.testing.assert_close(angle.grad, angle.cos())

    def test_displacement_determinant(self):
        for size in ((4,), (5, 4), (3, 4, 5)):
            frame = Coordinates(size)
            field = frame.centers(normalized=False) * .5
            jac = Flow().jacobian(field)
            ref = torch.eye(len(size)).expand_as(jac) * 1.5
            torch.testing.assert_close(jac, ref)
            ratio = Flow().determinant(field)
            torch.testing.assert_close(ratio, torch.full(size, 1.5 ** len(size)))
        collapsed = torch.zeros(5, 1, 2)
        torch.testing.assert_close(Flow().determinant(collapsed), torch.ones(5, 1))

    def test_small_displacements_survive_recentering(self):
        field = torch.tensor([[1.], [2. ** 30], [3.]], requires_grad=True)
        determinant = Flow().determinant(field)
        self.assertEqual(float(determinant[1].detach()), 2.)
        determinant[1].backward()
        torch.testing.assert_close(field.grad, torch.tensor([[-.5], [0.], [.5]]))
        centered = affine_2d(torch.tensor(0.), translation=torch.ones(2),
                             center=torch.full((2,), 2. ** 30))
        self.assertTrue(torch.equal(centered[:, -1], torch.ones(2)))
        frame = Coordinates((4097,), align_corners=True)
        matrix = identity(1)
        matrix[0, -1] = 2. ** -16
        transformed = frame.normalize_matrix(matrix)
        self.assertEqual(transformed[0, -1].item(), 2. ** -27)
        self.assertTrue(torch.equal(frame.pixel_matrix(transformed), matrix))

    def test_odd_size_frame_identities_are_exact(self):
        for size in ((41,), (7, 41), (41, 42, 97)):
            for align in (False, True):
                frame = Coordinates(size, align)
                matrix = identity(len(size), batches=2)
                self.assertTrue(torch.equal(frame.pixel_matrix(matrix), matrix))
                self.assertTrue(torch.equal(frame.normalize_matrix(matrix), matrix))
                points = torch.full((3, len(size)), 2. ** -30, requires_grad=True)
                output = frame.convert(points, frame)
                self.assertTrue(torch.equal(output, points))
                output.sum().backward()
                self.assertTrue(torch.equal(points.grad, torch.ones_like(points)))

    def test_invalid(self):
        for thunk in (lambda: Coordinates((1,), True).normalize(torch.zeros(1)),
                      lambda: Coordinates((2, 3)).pixels(torch.zeros(3)),
                      lambda: compose(identity(2), identity(3)),
                      lambda: affine_2d(sample(2), center=sample(1, 2)),
                      lambda: AffineGrid((2, 3), batches=False),
                      lambda: GridSample(2, units="absolute"),
                      lambda: GridSample(rank=4), lambda: Jitter(zoom=(0., 1.)),
                      lambda: Jitter(translate=(0., 1.2)),
                      lambda: Jitter(horizontal=2.), lambda: Flow(units="mm")):
            with self.assertRaises(ValueError):
                thunk()


class GridTraining(KernelCase):
    def test_native(self):
        self.assertLess(max(exercise(self.session)["errors"].values()), 3.e-6)

    def test_coordinates(self):
        for size, aligned in itertools.product(((3, 2), (2, 3, 4)), (True, False)):
            rank = len(size)
            inputs = dict(matrix=sample(rank, rank + 1), field=sample(2, *size, rank),
                          enabled=torch.rand(2, *size) > .3)
            op = AffineGrid(size, aligned)

            def reference(matrix, field, enabled):
                grid = F.affine_grid(matrix.expand(2, rank, rank + 1), (2, 3, *size), align_corners=aligned)
                return (grid + field) * enabled.unsqueeze(-1)

            self.compare(inputs, reference, lambda **vals: op(self.session, **vals))
            self.assertEqual(self.session.calls()[-1].footprint, op.estimate(self.session, **inputs))

    def test_field_and_image_derivatives(self):
        for mode, padding, align in itertools.product(("linear", "nearest", "cubic"),
                                                       ("zeros", "reflect", "replicate"), (True, False)):
            spec = GridSample(mode=mode, boundary=padding, align_corners=align)
            x = sample(2, 3, 4, 5)
            field = (torch.rand(2, 3, 3, 2) * 3. - 1.5).requires_grad_()
            extension = {"zeros": "zeros", "reflect": "reflection", "replicate": "border"}[padding]

            def reference(x, field):
                name = "nearest" if mode == "nearest" else "bi" + mode
                return F.grid_sample(x.double(), field.double(), mode=name,
                                     padding_mode=extension, align_corners=align).float()

            with self.subTest(mode=mode, padding=padding, aligned=align):
                self.compare(dict(x=x, field=field), reference,
                             lambda **kw: spec(self.session, **kw), atol=1.e-5)

    def test_batched_volumes(self):
        image = sample(2, 3, 4, 5, 2)
        flow = (torch.rand(2, 3, 4, 3) + .12).requires_grad_()
        op = GridSample(units="pixels", layout="channels_last", boundary="replicate")

        def reference(x, field):
            normalized = Coordinates((3, 4, 5)).normalize(field)
            grid = normalized.unsqueeze(0).expand(2, *normalized.shape)
            return F.grid_sample(x.movedim(-1, 1), grid, padding_mode="border",
                                 align_corners=False).movedim(1, -1)

        self.compare(dict(x=image, field=flow), reference, lambda **kw: op(self.session, **kw))

    def test_wrap_and_ties(self):
        x = torch.tensor([[0., 10., 20., 30.]])
        field = torch.tensor([[-.5], [1.5], [3.5], [7.]])
        op = GridSample(boundary="circular", units="pixels")
        self.check_close(op(self.session, x, field), torch.tensor([[15., 15., 15., 30.]]))
        nearest = GridSample(mode="nearest", units="pixels")
        self.check_close(nearest(self.session, x, field), torch.tensor([[0., 20., 0., 0.]]))
        centers = AffineGrid((1, 1), True)(self.session, identity(2))
        self.check_close(centers, torch.zeros_like(centers))

    def test_tiny_reflected_positions(self):
        x = torch.tensor([[0., 2. ** 70]])
        for sign, aligned in ((1., False), (-1., True)):
            point = torch.tensor([[sign * 2. ** -70]], requires_grad=True)
            op = GridSample(boundary="reflect", units="pixels", align_corners=aligned)
            y = op(self.session, x, point)
            self.assertEqual(y.item(), 1.)
            y.sum().backward()
            self.assertEqual(point.grad.item(), sign * 2. ** 70)

    def test_errors(self):
        x = sample(2, 3, 5, 6)
        matrix = identity(2)
        field = sample(2, 4, 4, 2)
        for thunk in (lambda: GridSample()(self.session, x, field, matrix=matrix),
                      lambda: GridSample(offset=True)(self.session, x),
                      lambda: GridSample(units="pixels")(self.session, x),
                      lambda: GridSample((5, 6))(self.session, x, field),
                      lambda: GridSample(boundary="reflect")(self.session, x, fill=sample(3)),
                      lambda: GridSample()(self.session, x, matrix=identity(2, batches=1)),
                      lambda: GridSample()(self.session, x, matrix=identity(1)),
                      lambda: AffineGrid((2, 3))(self.session, sample(2, 2)),
                      lambda: AffineGrid((2, 3))(self.session, identity(2), enabled=torch.ones(2, 3))):
            with self.assertRaises(ValueError):
                thunk()
        self.assertEqual(self.session.stats()["attempted"], 0)

    def test_shared_frozen(self):
        transform = Warp(self.session, (4, 5), displacement=True, fill_channels=3, device=self.device)
        image = sample(2, 3, 4, 5).to(self.device)
        estimate = transform.estimate(image)
        output = transform(image)
        self.check_close(output, image)
        output.sum().backward()
        self.assertEqual(self.session.calls()[-1].footprint, estimate)
        self.assertEqual(transform.field.grad.shape, (4, 5, 2))
        self.assertEqual(transform.matrix.grad.shape, (2, 3))
        transform.reset_parameters()
        expected = Coordinates((4, 5)).centers().expand(2, 4, 5, 2)
        self.check_close(transform.coordinates(batches=2), expected)
        dense = Warp(self.session, (4, 5), affine=False, displacement=True, batches=2)
        self.check_close(dense.coordinates(), expected)
        with self.assertRaises(ValueError):
            dense.coordinates(batches=1)
        with self.assertRaises(ValueError):
            Warp(self.session, (3, 4), affine=False)


class Fields(KernelCase):
    def test_constant_velocity(self):
        v = torch.tensor([.5, -.125]).expand(4, 6, 2).clone().requires_grad_()
        spec = Flow()
        for trial in (spec.integrate(self.session, v, steps=3), spec.integrate(self.session, v, steps=0)):
            self.check_close(trial, v)
        inverse = spec.invert(self.session, v, iterations=2)
        self.check_close(inverse, -v)
        self.check_close(spec.compose(self.session, v, inverse), torch.zeros_like(v))
        resized = spec.resize(self.session, v, (8, 12))
        self.check_close(resized, (2 * v[:1, :1]).expand_as(resized))
        torch.autograd.grad(resized.sum(), v)
        normalized = Flow(units="normalized")
        self.check_close(normalized.convert(spec.convert(v, "normalized"), "pixels"), v)

    def test_composition_broadcast(self):
        first = sample(5, 6, 2)
        second = sample(2, 5, 6, 2)
        spec = Flow(units="normalized")
        for outer, inner in ((first, second), (second, first), (second, second)):
            grid = Coordinates((5, 6)).centers() + inner
            target = F.grid_sample(outer.expand_as(second).movedim(-1, 1), grid.expand_as(second),
                                   padding_mode="border", align_corners=False)
            self.check_close(spec.compose(self.session, outer, inner), inner + target.movedim(1, -1))

    def test_replay_labels(self):
        generator = torch.Generator().manual_seed(452)
        state = generator.get_state()
        jiggle = Jitter(zoom=(.9, 1.2), angle=(-.5, .5), translate=(.1, .2))
        a = jiggle.draw((3, 5), 2, generator)
        generator.set_state(state)
        b = jiggle.draw((3, 5), 2, generator)
        self.assertTrue(torch.equal(a, b))
        images = torch.arange(30).reshape(2, 1, 3, 5).float().to(self.device)
        labels = images[:, 0].long() + 2 ** 40
        flip = Jitter(horizontal=1.)
        matrix = flip.draw((3, 5), 2, generator, device=self.device)
        self.check_close(flip.apply(self.session, images, matrix), images.flip(-1))
        self.same_data(flip.labels(self.session, labels, matrix), labels.cpu().flip(-1), index=1)
        off = identity(2)
        off[0, -1] = 10.
        single = labels[0].cpu()
        result = flip.labels(self.session, single, off, outside=2 ** 41)
        self.assertTrue(torch.equal(result, torch.full_like(single, 2 ** 41)))

    def test_invalid_displacements(self):
        velocity = sample(4, 6, 2)
        spec = Flow()
        with self.assertRaises(ValueError):
            spec.compose(self.session, velocity, sample(2, 3, 4, 2))
        with self.assertRaises(ValueError):
            spec.invert(self.session, velocity, iterations=0)
        with self.assertRaises(ValueError):
            spec.integrate(self.session, velocity, steps=40)
        with self.assertRaises(ValueError):
            Jitter().draw((2, 4), 2, None)
