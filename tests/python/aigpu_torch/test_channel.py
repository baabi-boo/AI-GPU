# SPDX-License-Identifier: Apache-2.0
"""Differentiable channel normalization and running statistics on B2."""

import itertools
import unittest

import torch
from torch import nn
import torch.nn.functional as F

from aigpu_torch.channel import ChannelNorm, ChannelNormNd, Population
from aigpu_torch.channel.state import Running
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from channel_roundtrip import exercise
from conv_roundtrip import sample
from kernel_case import KernelCase, LIBRARY


class Options(unittest.TestCase):
    def test_invalid(self):
        for args in (dict(mode="layer"), dict(mode="batch", groups=1),
                     dict(mode="group", groups=False), dict(mode="group"),
                     dict(mode="frozen", partitions=3), dict(mode="batch", eps=1.e-50),
                     dict(mode="instance", eps=0.), dict(mode="batch", layout="nhwc"),
                     dict(mode="batch", rms=True), dict(mode="instance", activation="exp"),
                     dict(mode="instance", partitions=257)):
            with self.subTest(options=args), self.assertRaises(ValueError):
                ChannelNorm(**args)

    def test_isolated_snapshots(self):
        original = Population(sample(3), sample(3))
        copy = original.snapshot()
        self.assertFalse(copy.mean.requires_grad)
        with torch.no_grad():
            original.mean.fill_(0.)
        self.assertFalse(torch.equal(original.mean, copy.mean))


class Reductions(KernelCase):
    def test_masked_training(self):
        self.assertLess(max(exercise(self.session, self.device)["errors"].values()), 3.e-6)

    def test_group_population(self):
        for rank, rms in itertools.product(range(4), (False, True)):
            shape = (2, 6, *([3] * rank))
            spec = ChannelNorm("group", 3, partitions=2, rms=rms)
            inputs = dict(x=sample(*shape), weight=sample(6), bias=sample(6))

            def golden(x, weight, bias):
                if not rms:
                    return F.group_norm(x, 3, weight, bias)
                grouped = x.reshape(2, 3, -1)
                values = grouped * torch.rsqrt(grouped.square().mean(-1, keepdim=True) + spec.eps)
                return (values.reshape(2, 6, -1) * weight[:, None] + bias[:, None]).reshape(shape)

            def trial(**values):
                r = spec(self.session, **values, save=True)
                self.assertEqual(r.statistics.inverse_std.shape, (2, 3))
                self.assertFalse(r.statistics.mean.requires_grad)
                if rms:
                    self.assertTrue(torch.equal(r.statistics.mean.cpu(), torch.zeros(2, 3)))
                return r.output

            self.compare(inputs, golden, trial, atol=2.e-4, rtol=2.e-4)

    def test_population_derivatives(self):
        ops = {"identity": lambda t: t, "silu": F.silu, "relu": F.relu, "gelu": F.gelu,
               "gelu_tanh": lambda t: F.gelu(t, approximate="tanh")}
        for label, fn in ops.items():
            inputs = dict(x=sample(2, 3, 4, 2), weight=sample(3), bias=sample(3),
                          mean=sample(3), variance=torch.rand(3).add_(.5).requires_grad_(),
                          residual=sample(2, 3, 4, 2))
            spec = ChannelNorm("frozen", activation=label)

            def golden(x, weight, bias, mean, variance, residual):
                affine = weight * torch.rsqrt(variance + spec.eps)
                centered = x - mean[:, None, None]
                return fn(centered * affine[:, None, None] + bias[:, None, None] + residual)

            def trial(mean, variance, **kwargs):
                return spec(self.session, **kwargs, population=Population(mean, variance)).output

            self.compare(inputs, golden, trial)

    def test_layouts_and_mask(self):
        x = sample(2, 4, 3, 5)
        residual = sample(2, 4, 3, 5)
        weight = sample(4)
        mask = torch.tensor([[[True, True, False, True, False]] * 3, [[False] * 5] * 3])
        for mode in ("batch", "instance", "group"):
            opts = dict(groups=2) if mode == "group" else {}
            source = ChannelNorm(mode, **opts)
            normal = source(self.session, x, weight, enabled=mask, residual=residual, save=True)
            cl = x.contiguous(memory_format=torch.channels_last)
            reordered = source(self.session, cl, weight, enabled=mask, residual=residual, save=True)
            self.assertTrue(reordered.output.is_contiguous(memory_format=torch.channels_last))
            last = ChannelNorm(mode, layout="channels_last", **opts)
            transposed = last(self.session, x.movedim(1, -1), weight, enabled=mask,
                              residual=residual.movedim(1, -1), save=True)
            self.assertTrue(torch.equal(normal.output, transposed.output.movedim(-1, 1)))
            self.assertTrue(torch.equal(normal.output, reordered.output))
            self.assertTrue(torch.equal(normal.statistics.mean, transposed.statistics.mean))
            self.assertFalse(bool(normal.output[1].count_nonzero()))
            if mode != "batch":
                self.assertFalse(bool(normal.statistics.inverse_std[1].count_nonzero()))
            seed = torch.randn_like(x)
            first = torch.autograd.grad(normal.output, (x, weight, residual), seed)
            second = torch.autograd.grad(transposed.output.movedim(-1, 1), (x, weight, residual), seed)
            for a, b in zip(first, second, strict=True):
                self.assertTrue(torch.equal(a, b))

    def test_fixed_running_state_and_estimate(self):
        x = sample(2, 4, 3)
        p = Population(torch.zeros(4), torch.ones(4))
        spec = ChannelNorm("instance", partitions=3)
        options = dict(population=p, momentum=.5, save=True)
        estimate = spec.estimate(self.session, x, **options)
        before = spec.estimate(self.session, x, gradients=(), **options)
        self.assertEqual(before.outputs, x.numel() * 4 + 2 * (8 + 4) * 4)
        self.assertEqual(estimate.outputs, before.outputs + x.numel() * 4)
        values = spec(self.session, x, **options)
        self.assertEqual(before, self.session.calls()[-1].footprint)
        values.output.sum().backward()
        self.assertEqual(estimate, self.session.calls()[-1].footprint)
        self.assertTrue(torch.equal(p.mean, torch.zeros_like(p.mean)))
        self.assertTrue(torch.equal(p.variance, torch.ones_like(p.variance)))
        self.check_close(values.updated.mean, .5 * x.mean((0, 2)))
        self.check_close(values.updated.variance, .5 + .5 * x.var(2).mean(0))
        with Session(LIBRARY, budget=Budget(staging_bytes=before.staging - 1)) as small:
            with self.assertRaises(ResourceError):
                spec(small, x, **options)
            self.assertFalse(small.calls())

    def test_input_errors(self):
        x = sample(2, 4, 3)
        pop = Population(torch.zeros(4), torch.ones(4))
        op = ChannelNorm("batch")
        invalid = [
            lambda: op(self.session, x, sample(5)),
            lambda: op(self.session, x, population=pop),
            lambda: op(self.session, x, momentum=.2),
            lambda: op(self.session, x, population=Population(sample(4), pop.variance), momentum=.5),
            lambda: op(self.session, x, population=pop, momentum=-.1),
            lambda: op(self.session, x, enabled=torch.ones(2, 4, 3)),
            lambda: op(self.session, x, enabled=torch.full((2, 3), 2, dtype=torch.uint8)),
            lambda: ChannelNorm("frozen")(self.session, x),
            lambda: ChannelNorm("frozen")(self.session, x, population=pop, momentum=.1),
            lambda: ChannelNorm("instance", partitions=4)(self.session, x),
            lambda: ChannelNorm("group", 3)(self.session, x),
            lambda: ChannelNorm("group", 2)(self.session, x, population=pop),
            lambda: op.estimate(self.session, x, population=pop, momentum=.5, gradients=("mean",)),
        ]
        for i, thunk in enumerate(invalid):
            with self.subTest(i=i), self.assertRaises(ValueError):
                thunk()

    def test_saved_version(self):
        p = Population(sample(2), torch.ones(2))
        x = sample(2, 2, 3)
        out = ChannelNorm("frozen")(self.session, x, population=p)
        p.variance.add_(1.)
        with self.assertRaisesRegex(RuntimeError, "inplace operation"):
            out.output.sum().backward()


class Modules(KernelCase):
    def test_training_and_export(self):
        for kind in (nn.BatchNorm1d, nn.BatchNorm2d, nn.BatchNorm3d, nn.InstanceNorm1d,
                     nn.InstanceNorm2d, nn.InstanceNorm3d):
            with self.subTest(kind=kind):
                rank = int(kind.__name__[-2])
                shape = (2, 4, *([3] * rank))
                reference = kind(4, track_running_stats=True, affine=True, momentum=.3)
                layer = ChannelNormNd.from_module(self.session, reference)
                for training in (True, True, False):
                    reference.train(training)
                    layer.train(training)
                    a = sample(*shape)
                    b = a.detach().clone().requires_grad_()
                    y = reference(a)
                    z = layer(b)
                    self.check_close(z, y)
                    seed = torch.randn_like(y)
                    y.backward(seed)
                    z.backward(seed)
                    self.check_close(a.grad, b.grad)
                    self.check_close(reference.weight.grad, layer.weight.grad)
                    self.check_close(reference.bias.grad, layer.bias.grad)
                    for key, value in reference.state_dict().items():
                        self.check_close(layer.state_dict()[key], value)
                exported = layer.export()
                self.assertIs(type(exported), kind)
                self.assertFalse(exported.training)
                self.check_close(exported(a), reference(a))
                self.assertIsNot(exported.weight, layer.weight)
                self.assertIs(layer.export(share=True).running_mean, layer.running_mean)

    def test_batch_counter_and_accumulation(self):
        for momentum in (0., 1., None):
            ref = nn.BatchNorm1d(2, affine=False, momentum=momentum)
            layer = ChannelNormNd.from_module(self.session, ref)
            for i in range(4):
                x = sample(4, 2) + i
                self.check_close(ref(x), layer(x))
                self.check_close(ref.running_mean, layer.running_mean)
                self.check_close(ref.running_var, layer.running_var)
                self.assertEqual(layer.num_batches_tracked.item(), i + 1)
            layer.reset_running_stats()
            self.check_close(layer.running_mean, torch.zeros(2))
            self.check_close(layer.running_var, torch.ones(2))
            self.assertEqual(layer.num_batches_tracked.item(), 0)

    def test_unbatched_instances_and_masks(self):
        original = nn.InstanceNorm2d(3, affine=True)
        model = ChannelNormNd.from_module(self.session, original, share=True)
        self.assertIs(model.weight, original.weight)
        image = sample(3, 4, 5)
        self.check_close(model(image), original(image))
        residual = torch.zeros_like(image)
        mask = torch.ones(4, 5, dtype=torch.bool)
        self.check_close(model(image, enabled=mask, residual=residual), original(image))
        self.assertIsNone(model.population)
        self.check_close(model.eval()(image), original.eval()(image))

    def test_group_export(self):
        group = nn.GroupNorm(2, 4)
        model = ChannelNormNd.from_module(self.session, group)
        exported = model.export(share=True)
        self.assertIs(exported.bias, model.bias)
        self.assertIsNot(model.weight, group.weight)
        x = sample(3, 4, 7)
        self.check_close(exported(x), model(x))
        with self.assertRaises(ValueError):
            ChannelNormNd(self.session, 4, ChannelNorm("group", groups=2, rms=True)).export()

    def test_training_after_evaluation_before_backward(self):
        original = nn.BatchNorm2d(3)
        model = ChannelNormNd.from_module(self.session, original).to(self.device)
        first = sample(2, 3, 4, 5).to(self.device)
        trial = model.eval()(first)
        model.train()
        with torch.no_grad():
            second = model(first)
            third = model(first + 1.)
        result = model(first)
        self.assertEqual(model.num_batches_tracked.item(), 3)
        first_gradient, = torch.autograd.grad(trial.sum(), (first,))
        expected = torch.full_like(first, 1 / (1 + original.eps) ** .5)
        self.check_close(first_gradient, expected)
        result.square().sum().backward()
        self.assertFalse(second.requires_grad or third.requires_grad)

    def test_reject_state_alias_and_late_change(self):
        layer = ChannelNormNd.from_module(self.session, nn.BatchNorm1d(4))
        layer.running_var = layer.running_mean
        with self.assertRaisesRegex(ValueError, "separate"):
            layer(sample(3, 4))
        p = Population(torch.zeros(4), torch.ones(4))
        running = Running.capture(p, channels=4, device=p.mean.device, reads=())
        p.mean.add_(1.)
        with self.assertRaisesRegex(RuntimeError, "changed"):
            running.publish(Population(torch.ones(4), torch.full((4,), 4.)))
        self.check_close(p.variance, torch.ones(4))

    def test_instance_counter_sharing_storage(self):
        source = nn.InstanceNorm1d(2, track_running_stats=True)
        layer = ChannelNormNd.from_module(self.session, source)
        layer.running_mean = layer.num_batches_tracked.reshape(1).view(torch.float32)
        old = {name: value.clone() for name, value in layer.state_dict().items()}
        with self.assertRaisesRegex(ValueError, "separate"):
            layer(torch.ones(2, 2, 3))
        for name, value in layer.state_dict().items():
            self.assertTrue(torch.equal(value, old[name]))
        self.assertEqual(self.session.stats()["attempted"], 0)

    def test_import_ignores_global_dtype(self):
        source = nn.BatchNorm2d(2, dtype=torch.float32)
        previous = torch.get_default_dtype()
        try:
            torch.set_default_dtype(torch.float64)
            model = ChannelNormNd.from_module(self.session, source)
            self.assertEqual(model.weight.dtype, torch.float32)
            x = torch.randn(2, 2, 3, 4, dtype=torch.float32)
            self.check_close(model(x), source(x))
        finally:
            torch.set_default_dtype(previous)

    def test_empty_singleton_and_bad_inputs_do_not_publish(self):
        m = ChannelNormNd.from_module(self.session, nn.BatchNorm1d(2))
        old = {name: t.detach().clone() for name, t in m.state_dict().items()}
        x = sample(4, 2)
        empty = m(x, enabled=torch.zeros(4, dtype=torch.bool))
        self.assertEqual(empty.count_nonzero().item(), 0)
        with self.assertRaises(KernelError):
            m(x, enabled=torch.tensor([True, False, False, False]))
        with self.assertRaises(KernelError):
            m(torch.full_like(x, float("nan")))
        for key, value in old.items():
            self.check_close(m.state_dict()[key], value)

    def test_invalid_stages(self):
        layer = nn.BatchNorm2d(2)
        handle = layer.register_forward_hook(lambda *args: None)
        with self.assertRaises(ValueError):
            ChannelNormNd.from_module(self.session, layer)
        handle.remove()
        model = ChannelNormNd.from_module(self.session, layer)
        with self.assertRaises(ValueError):
            model(sample(2, 2, 4))
        with self.assertRaises(ValueError):
            model(sample(2, 5, 2, 2))
        with self.assertRaises(ValueError):
            ChannelNormNd(self.session, 2, ChannelNorm("group", 2), track_running_stats=True)
        with self.assertRaises(ValueError):
            ChannelNormNd.from_module(self.session, nn.Linear(2, 2))

    def test_narrowing_rejects_together(self):
        state = Population(torch.zeros(2, dtype=torch.float16), torch.ones(2, dtype=torch.float16))
        captured = Running.capture(state, channels=2, device=state.mean.device, reads=())
        with self.assertRaisesRegex(ValueError, "overflow"):
            captured.publish(Population(torch.ones(2), torch.full((2,), 1.e20)))
        self.assertTrue(torch.equal(state.mean, torch.zeros(2)))
        self.assertTrue(torch.equal(state.variance, torch.ones(2)))
