# SPDX-License-Identifier: Apache-2.0
"""Check output grids, interpolation matrices, kernel pullbacks and blocked execution."""

from fractions import Fraction
import itertools
import math
import unittest

import torch

from aigpu_torch.audio.resample import OutputRange, Resample, Resampler
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from kernel_case import KernelCase, LIBRARY
from resample_roundtrip import reference, run


class Geometry(unittest.TestCase):
    def test_ratios(self):
        spec = Resample(44100, 16000)
        self.assertEqual((spec.up, spec.down), (160, 441))
        self.assertEqual(spec.center(3), Fraction(1323, 160))
        self.assertEqual(spec.output_size(44100), 16000)
        self.assertEqual(spec.radius, 17)
        self.assertEqual(spec.support(OutputRange(0, 2)), (-16, 20))
        self.assertEqual(spec.support(OutputRange(0, 2), delays=True), (-17, 21))
        self.assertEqual(spec.lengths(torch.tensor([0, 44100, 22050])).tolist(), [0, 16000, 8000])
        self.assertEqual(spec.lengths(torch.tensor([0, 44100, 22050]), OutputRange(7999, 4)).tolist(), [0, 4, 1])

    def test_exact_support(self):
        for a, b in ((1, 1), (3, 5), (5, 3), (44100, 48000), (48000, 44100), (2**32 - 1, 2**32 - 5)):
            for cutoff in (.5, .8, .975, 1.):
                s = Resample(a, b, rolloff=cutoff)
                r = Fraction(6 * max(a, b), b) / Fraction(s.rolloff)
                self.assertEqual(s.radius, math.ceil(r))
                windows = list(s.portions(100, 7))
                self.assertEqual(sum(p.count for p in windows), s.output_size(100))
                self.assertEqual(windows[-1].stop, s.output_size(100))

    def test_large_grid(self):
        n = 2**32 - 1
        s = Resample(1, n)
        with self.assertRaises(ValueError):
            s.lengths(torch.tensor([n]))
        portion = OutputRange(n * n - 3, 3)
        self.assertEqual(s.lengths(torch.tensor([n, n - 1]), portion).tolist(), [3, 0])
        self.assertEqual(s.output_size(n), n * n)
        self.assertEqual(math.floor(s.center(portion.first)), n - 1)

    def test_invalid(self):
        for config in (dict(lobes=0), dict(rolloff=0.), dict(beta=12.), dict(window="rect"),
                       dict(padding="reflect", normalization="valid"), dict(table=1)):
            with self.assertRaises(ValueError):
                Resample(4, 3, **config)
        with self.assertRaises(ValueError):
            Resample(2**24, 1)
        with self.assertRaises(ValueError):
            OutputRange((1 << 64) - 1, 1)


class Sampling(KernelCase):
    def test_native(self):
        run(self.session)

    def test_matrix(self):
        for mode, padding, norm, ratio in itertools.product(
                ("kaiser", "hann", "blackman"), ("zero", "reflect", "border", "circular"),
                ("normalize", "raw"), ((3, 5), (5, 3))):
            spec = Resample(*ratio, lobes=3, window=mode, padding=padding, normalization=norm)
            lengths = torch.tensor([0, 4, 8])
            args = dict(x=torch.randn(3, 2, 8, requires_grad=True),
                        delays=torch.tensor([0., -.3, .15], requires_grad=True),
                        rolloff=torch.tensor(.89, requires_grad=True))
            if mode == "kaiser":
                args.update(beta=torch.tensor(5., requires_grad=True))
            self.compare(args, lambda **kw: reference(spec, lengths=lengths, **kw),
                         lambda x, **kw: spec(self.session, x, lengths, **kw), atol=2.e-5, rtol=1.e-4)

    def test_enabled_prefix(self):
        x = torch.ones(2, 2, 7, requires_grad=True)
        lengths = torch.tensor([7, 3])
        spec = Resample(9, 5, normalization="valid")
        result = spec(self.session, x, lengths)
        self.check_close(result[0], torch.ones_like(result[0]))
        self.check_close(result[1], torch.tensor([[1., 1., 0., 0.]]).expand(2, 4))
        result.sum().backward()
        self.assertEqual(x.grad[1, :, 3:].count_nonzero().item(), 0)

    def test_table_equivalence(self):
        x = torch.randn(1, 1, 13, requires_grad=True)
        g = torch.tensor([-.25], requires_grad=True)
        a, b = Resample(2, 7, table=True), Resample(2, 7, table=False)
        y, z = a(self.session, x, delays=g), b(self.session, x, delays=g)
        self.check_close(y, z, atol=0., rtol=0.)
        grad = torch.randn_like(y)
        expected = torch.autograd.grad(y, (x, g), grad)
        actual = torch.autograd.grad(z, (x, g), grad)
        for lhs, rhs in zip(actual, expected):
            self.check_close(lhs, rhs, atol=0., rtol=0.)
        self.assertGreater(a.estimate(self.session, x).scratch, b.estimate(self.session, x).scratch)

    def test_crop_gradients(self):
        spec = Resample(15, 22, window="kaiser", lobes=4)
        x = torch.randn(2, 1, 11, requires_grad=True)
        delays = torch.tensor([.125, -.25], requires_grad=True)
        rolloff = torch.tensor(.92, requires_grad=True)
        beta = torch.tensor(2., requires_grad=True)
        args = dict(delays=delays, rolloff=rolloff, beta=beta)
        lengths = torch.tensor([11, 8])
        y = spec(self.session, x, lengths, **args)
        blocks = list(spec.blocks(self.session, x, 3, lengths, **args))
        self.assertEqual(blocks[0][0], OutputRange(0, 3))
        joined = torch.cat([z for _, z in blocks], dim=2)
        self.check_close(joined, y, atol=0., rtol=0.)
        seed = torch.randn_like(y)
        expected = torch.autograd.grad(y, (x, delays, rolloff, beta), seed)
        actual = torch.autograd.grad(joined, (x, delays, rolloff, beta), seed)
        for lhs, rhs in zip(actual, expected):
            self.check_close(lhs, rhs)

    def test_geometry_outside_int32(self):
        spec = Resample(1, 2**32 - 1, lobes=2, padding="border", normalization="normalize")
        x = torch.tensor([[[1., 7.]]])
        n = spec.output_size(2)
        result = spec(self.session, x, portion=OutputRange(n - 1, 1))
        self.assertEqual(result.shape, (1, 1, 1))
        self.assertTrue(torch.isfinite(result).all())

    def test_module_shape_and_parameters(self):
        s = Resample(3, 4, window="kaiser", beta=4., rolloff=.94)
        module = Resampler(self.session, s, learn_rolloff=True, learn_beta=True, device=self.device)
        self.assertEqual(set(module.state_dict()), {"raw_beta", "raw_rolloff"})
        self.assertIn("learn_beta=True", repr(module))
        for shape in ((9,), (2, 9), (3, 2, 9)):
            x = torch.randn(shape, device=self.device, requires_grad=True)
            y = module(x)
            self.assertEqual(y.shape, (*shape[:-1], 12))
            y.square().sum().backward()
            self.assertTrue(all(torch.isfinite(p.grad).item() for p in module.parameters()))
            self.assertTrue(x.grad.abs().sum().item() > 0.)

    def test_limits(self):
        x = torch.randn(2, 3, 12, requires_grad=True)
        s = Resample(5, 3)
        n = s.estimate(self.session, x)
        with Session(LIBRARY, budget=Budget(staging_bytes=n.staging - 1)) as session:
            with self.assertRaises(ResourceError):
                s.estimate(session, x)
            self.assertFalse(session.calls())
        for kwargs in (dict(rolloff=torch.tensor(1.1)), dict(beta=torch.tensor(.1)),
                       dict(lengths=torch.tensor([-1, 3])), dict(portion=OutputRange(4, 5))):
            with self.assertRaises(ValueError):
                s(self.session, x, **kwargs)
        with self.assertRaises(KernelError):
            s(self.session, x, delays=torch.tensor([.75, .125]))

    def test_backward_versions(self):
        x = torch.randn(2, 1, 8)
        rolloff = torch.tensor(.8, requires_grad=True)
        y = Resample(7, 8)(self.session, x, rolloff=rolloff)
        with torch.no_grad():
            rolloff.fill_(.9)
        with self.assertRaises(RuntimeError):
            y.sum().backward()
        self.assertEqual(self.session.stats()["completed"], 1)


class Crops(KernelCase):
    def test_peak_and_traffic(self):
        from aigpu_torch.audio.conversion import Conversion
        s = Resample(11, 13, lobes=3)
        x = torch.randn(2, 1, 34, requires_grad=True)
        cap = s.estimate(self.session, x, portion=OutputRange(0, 5)).staging
        operation = Conversion(s, maximum=30, allow_direct=False)
        with Session(LIBRARY, budget=Budget(staging_bytes=cap)) as limited:
            plan = operation.plan(limited, x)
            self.assertEqual(plan.maximum, 5)
            self.assertEqual(tuple(plan.portions())[-1].count, 1)
            self.assertEqual(plan.full.staging, cap)
            self.assertFalse(limited.calls())
            out = operation(limited, x)
            out.sum().backward()
            stats = limited.stats()
            self.assertEqual(stats["completed"], plan.calls)
            self.assertEqual(stats["input_bytes"] + stats["output_bytes"], plan.transfers)
            self.assertEqual(stats["peak_staging"], plan.full.staging)
            self.assertEqual(stats["peak_device"], plan.full.device)
        self.check_close(out, s(self.session, x), atol=0., rtol=0.)

    def test_direct_policy(self):
        from aigpu_torch.audio.conversion import Conversion
        s = Resample(1, 101, lobes=3)
        x = torch.randn(1, 1, 2)
        op = Conversion(s)
        n = Resample(1, 101, lobes=3, table=False).estimate(self.session, x)
        with Session(LIBRARY, budget=Budget(staging_bytes=n.staging)) as limited:
            plan = op.plan(limited, x)
            self.assertFalse(plan.spec.table)
            self.assertEqual(plan.crops, 1)
            self.check_close(op(limited, x), s(self.session, x), atol=0., rtol=0.)
        with Session(LIBRARY, budget=Budget(staging_bytes=2)) as limited:
            with self.assertRaises(ResourceError):
                op.plan(limited, x)
        with self.assertRaises(ResourceError):
            Conversion(s, maximum=1, max_crops=20)(self.session, x)

    def test_huge_table(self):
        from aigpu_torch.audio.conversion import Conversion
        spec = Resample(1, 2**24, lobes=2**20, rolloff=1.)
        for batches in (2**16, 2**17):
            x = torch.ones(batches, 1, 1)
            delays = torch.zeros(batches)
            if batches == 2**17:
                with self.assertRaisesRegex(ResourceError, "request needs"):
                    Conversion(spec).plan(self.session, x, delays=delays)
            plan = Conversion(spec, max_crops=batches).plan(self.session, x, delays=delays)
            self.assertFalse(plan.spec.table)
            self.assertLessEqual(plan.full.staging, self.session.budget.staging_bytes)
            self.assertLessEqual(plan.crops, batches)
            with self.assertRaises(ResourceError):
                Conversion(spec, allow_direct=False).plan(self.session, x, delays=delays)
        self.assertFalse(self.session.calls())
