# SPDX-License-Identifier: Apache-2.0
import itertools
import math
import unittest

import torch
from torch import nn
import torch.nn.functional as F

from conv_roundtrip import exercise, sample
from kernel_case import KernelCase
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.nn import bind, sessions
from aigpu_torch.vision import ConvNd, Convolution, Tiles, Window, fold_batch_norm


class Geometry(unittest.TestCase):
    def test_resolution(self):
        for length, k, stride, dilation in itertools.product(range(1, 12), (1, 2, 3), (1, 2, 4), (1, 3)):
            a = Window.resolve((length,), k, stride=stride, dilation=dilation, padding="same")
            b = Window.resolve((length,), k, stride=stride, dilation=dilation, padding="same_lower")
            self.assertEqual(a.target, ((length + stride - 1) // stride,))
            self.assertEqual(a.padding[0], b.padding[0][::-1])
            self.assertEqual(a.adjoint().adjoint(), a)
            self.assertEqual(a.taps, k)
            self.assertEqual(a.sites, b.sites)

    def test_receptive_field(self):
        field = Window.resolve((6, 9), (2, 3), stride=(1, 2), padding=((1, 2), (3, 1)), dilation=(2, 3))
        self.assertEqual(field.receptive_field((0, 1)), ((-1, 2), (-1, 6)))
        self.assertEqual(field.target, (7, 4))
        with self.assertRaises(ValueError):
            field.receptive_field((7, 0))
        with self.assertRaises(ValueError):
            field.adjoint().receptive_field((0, 0))
        self.assertEqual(field.adjoint().target, field.source)

    def test_malformed(self):
        for options in (dict(stride=True), dict(layout="chw"), dict(algorithm="cudnn"),
                        dict(groups=0), dict(alpha=0), dict(beta=math.inf), dict(transpose=1),
                        dict(padding=((-1, 1),)), dict(transpose=True, algorithm="lowered"),
                        dict(output_padding=1), dict(padding="same", transpose=True)):
            with self.subTest(**options), self.assertRaises((TypeError, ValueError)):
                Convolution(**options)
        for options in (dict(transpose=True, stride=2, output_padding=2), dict(padding=(-1,)),
                        dict(stride=(1, 1)), dict(padding=3, boundary="reflect"),
                        dict(dilation=3), dict(output_size=(2,)), dict(boundary="edge"),
                        dict(padding=((-1, 1),)), dict(padding=(1, 2))):
            with self.subTest(**options), self.assertRaises(ValueError):
                Window.resolve((3,), 3, **options)

    def test_immutable_settings(self):
        padding = [[1, 2], [2, 0]]
        policy = Convolution(padding=padding)
        padding[0][0] = 123
        self.assertEqual(policy.padding, ((1, 2), (2, 0)))
        self.assertIsInstance(hash(policy), int)


class Training(KernelCase):
    def test_encoder_decoder(self):
        self.assertLess(max(exercise(self.session)["errors"].values()), 3.e-6)

    def test_epilogues(self):
        functions = {
            "identity": lambda x: x, "relu": F.relu, "silu": F.silu, "gelu": F.gelu,
            "gelu_tanh": lambda x: F.gelu(x, approximate="tanh"), "sigmoid": torch.sigmoid,
            "squared_relu": lambda x: F.relu(x).square(),
        }
        args = dict(x=sample(2, 4, 7), weight=sample(6, 2, 3), bias=sample(6), gain=sample(6),
                    residual=sample(2, 6, 5), enabled=torch.rand(2, 5) > .25)
        for name, fn in functions.items():
            op = Convolution(groups=2, activation=name, alpha=-.5, beta=.4)

            def reference(x, weight, bias, gain, residual, enabled):
                core = F.conv1d(x, weight, groups=2)
                activated = fn(core * op.alpha + bias[:, None])
                return enabled[:, None] * (activated * gain[:, None] + op.beta * residual)

            with self.subTest(name=name):
                self.compare(args, reference, lambda **kw: op(self.session, **kw))

    def test_borders_and_adjoint(self):
        for border in ("zeros", "reflect", "replicate", "circular"):
            for algo in ("indexed", "direct", "lowered"):
                with self.subTest(border=border, algorithm=algo):
                    spec = Convolution(stride=(2, 3), padding=((1, 2), (0, 1)), dilation=(2, 1),
                                       boundary=border, groups=2, algorithm=algo)
                    values = dict(x=sample(2, 4, 4, 5), weight=sample(6, 2, 2, 3))

                    def reference(x, weight):
                        mode = "constant" if border == "zeros" else border
                        image = F.pad(x, (0, 1, 1, 2), mode=mode)
                        return F.conv2d(image, weight, stride=spec.stride, groups=2, dilation=spec.dilation)

                    output = self.compare(values, reference, lambda **kw: spec(self.session, **kw))
                    direction = torch.randn_like(output.cpu())
                    expected = torch.autograd.grad(reference(**values), values["x"], direction)[0]
                    reverse = spec.adjoint((4, 5), (2, 3))
                    trial = reverse(self.session, direction, values["weight"])
                    self.check_close(trial, expected)

    def test_unbatched_channel_last(self):
        op = Convolution(layout="channels_last", transpose=True, stride=2, padding=1)
        args = dict(x=sample(4, 3, 4, 3), weight=sample(3, 2, 3, 2, 3), bias=sample(2),
                    enabled=torch.rand(8, 4, 8) > .1)

        def reference(x, weight, bias, enabled):
            result = F.conv_transpose3d(x.movedim(-1, 0), weight, bias, stride=2,
                                        padding=1, output_padding=(1, 0, 1))
            return result.movedim(0, -1) * enabled[..., None]

        self.compare(args, reference, lambda **kw: op(self.session, output_size=(8, 4, 8, 2), **kw))
        with self.assertRaises(ValueError):
            op(self.session, output_size=(8, 4, 8, 3), **args)

    def test_memory_format(self):
        for rank, memory, conv in [(2, torch.channels_last, F.conv2d),
                                   (3, torch.channels_last_3d, F.conv3d)]:
            x = sample(2, 4, *([4] * rank)).to(memory_format=memory)
            args = dict(x=x, weight=sample(4, 1, *([2] * rank)), residual=torch.randn_like(x))
            spec = Convolution(groups=4, padding="same")

            def reference(x, weight, residual):
                padded = F.pad(x, (0, 1) * rank)
                return conv(padded, weight, groups=4) + residual

            out = self.compare(args, reference, lambda **kw: spec(self.session, **kw))
            self.assertTrue(out.is_contiguous(memory_format=memory))

    def test_selective_gradients_and_estimate(self):
        inputs = dict(x=sample(2, 3, 4), weight=sample(6, 1, 2), bias=sample(6),
                      residual=sample(2, 6, 3), gain=sample(6))
        op = Convolution(groups=3, algorithm="lowered", activation="relu")
        for key in inputs:
            values = {k: v if k == key else v.detach() for k, v in inputs.items()}
            cost = op.estimate(self.session, **values)
            op(self.session, **values).sum().backward()
            backward = self.session.calls()[-1]
            self.assertEqual(backward.gradients, (key,))
            self.assertEqual(backward.footprint, cost)

    def test_errors(self):
        x, w = sample(2, 2, 7), sample(4, 2, 3)
        op = Convolution()
        bad = [
            dict(bias=sample(1, 4)), dict(gain=sample(3)), dict(enabled=torch.ones(2, 5)),
            dict(residual=sample(4, 5)), dict(enabled=torch.full((2, 5), 2, dtype=torch.uint8)),
            dict(output_size=(5,)), dict(gain=sample(4).double()),
        ]
        for options in bad:
            with self.subTest(keys=options.keys()), self.assertRaises(ValueError):
                op(self.session, x, w, **options)
        with self.assertRaises(ValueError):
            op(self.session, x, w.to(self.device))
        with self.assertRaises(ValueError):
            op.estimate(self.session, x, w, gradients=("bias",))
        with self.assertRaises(KernelError):
            op(self.session, x, w * float("nan"))
        result = op(self.session, x, w)
        with torch.no_grad():
            w.add_(1.)
        with self.assertRaises(RuntimeError):
            result.sum().backward()


class Layers(KernelCase):
    def test_module_compatibility(self):
        for transpose, modules in ((False, (nn.Conv1d, nn.Conv2d, nn.Conv3d)),
                                   (True, (nn.ConvTranspose1d, nn.ConvTranspose2d, nn.ConvTranspose3d))):
            for rank, cls in enumerate(modules, 1):
                with self.subTest(cls=cls):
                    config = dict(output_padding=1) if transpose else dict(padding_mode="replicate")
                    layer = cls(4, 6, 3, groups=2, stride=2, padding=1, bias=(rank != 1), **config).eval()
                    layer.weight.requires_grad_(False)
                    state = torch.get_rng_state()
                    bound = ConvNd.from_module(self.session, layer)
                    shared = ConvNd.from_module(self.session, layer, share=True)
                    self.assertTrue(torch.equal(state, torch.get_rng_state()))
                    self.assertIs(shared.weight, layer.weight)
                    self.assertIsNot(bound.weight, layer.weight)
                    self.assertFalse(bound.training or bound.weight.requires_grad)
                    exported = bound.export()
                    self.assertIs(type(exported), cls)
                    self.assertIsNot(exported.weight, bound.weight)
                    self.assertEqual(layer.state_dict().keys(), bound.state_dict().keys())
                    x = sample(2, 4, *([3] * rank))
                    self.check_close(bound(x), layer(x))
                    self.check_close(bound(x), exported(x))
                    self.assertIn("kernel_size", repr(bound))

    def test_fold_batch_norm(self):
        for transpose in (False, True):
            op = Convolution(groups=2, stride=2, transpose=transpose, alpha=-.6)
            module = ConvNd(self.session, 4, 6, (2, 3), bias=False, gain=True, spec=op).eval()
            bn = nn.BatchNorm2d(6).eval()
            with torch.no_grad():
                module.gain.copy_(sample(6))
                bn.weight.copy_(sample(6))
                bn.bias.copy_(sample(6))
                bn.running_mean.copy_(sample(6))
                bn.running_var.copy_(torch.rand(6))
            x = sample(3, 4, 5, 6)
            fused = fold_batch_norm(module, bn)
            self.assertEqual(len(list(fused.parameters())), 0)
            expected = bn(module(x))
            self.check_close(fused(x), expected)
            self.check_close(torch.autograd.grad(fused(x).sum(), x)[0],
                             torch.autograd.grad(expected.sum(), x)[0])
            with self.assertRaises(ValueError):
                fold_batch_norm(module, bn.train())
            with self.assertRaises(ValueError):
                module.export()

    def test_fold_batch_norm_channel_axis(self):
        norm = nn.BatchNorm1d(2).eval()
        with torch.no_grad():
            norm.bias.copy_(torch.tensor([1., 2.]))
        for layout in ("preserve", "channels_last"):
            op = Convolution(layout=layout)
            layer = ConvNd(self.session, 1, 2, (1,), spec=op, bias=False).eval()
            with torch.no_grad():
                layer.weight.zero_()
            if layout == "channels_last":
                x = torch.ones(1, 2, 1)
                self.assertEqual(norm(layer(x)).tolist(), [[[1., 1.], [2., 2.]]])
                with self.assertRaisesRegex(ValueError, "channel-first"):
                    fold_batch_norm(layer, norm)
            else:
                x = torch.ones(1, 2)
                self.assertEqual(norm(layer(x)).tolist(), [[1., 2.], [1., 2.]])
                fused = fold_batch_norm(layer, norm)
                with self.assertRaisesRegex(ValueError, "batch dimension"):
                    fused(x)
                self.check_close(fused(x[None]), norm(layer(x[None])))

        image = sample(1, 2, 3, 4).to(memory_format=torch.channels_last)
        conv = ConvNd(self.session, 2, 2, (1, 1)).eval()
        norm2 = nn.BatchNorm2d(2).eval()
        self.check_close(fold_batch_norm(conv, norm2)(image), norm2(conv(image)))

    def test_invalid_adapters(self):
        layer = nn.Conv2d(2, 2, 1)
        hook = layer.register_forward_hook(lambda m, a, y: y)
        with self.assertRaises(ValueError):
            ConvNd.from_module(self.session, layer)
        hook.remove()
        for opts in (dict(spec=Convolution(padding=((1, 2), (0, 0)))),
                     dict(spec=Convolution(layout="channels_last")), dict(gain=True)):
            with self.assertRaises(ValueError):
                ConvNd(self.session, 2, 2, 1, rank=2, **opts).export()
        with self.assertRaises(ValueError):
            ConvNd(self.session, 2, 2, 1)

    def test_session_and_update(self):
        layer = ConvNd(self.session, 4, 4, 3, rank=1, gain=True, device=self.device)
        x = sample(2, 4, 8).to(self.device)
        with Session(self.session.library) as other:
            bind(layer, other)
            self.assertEqual(sessions(layer), (other,))
            cost = layer.estimate(x)
            initial = layer(x).square().mean()
            initial.backward()
            self.assertEqual(other.calls()[-1].footprint, cost)
            with torch.no_grad():
                for parameter in layer.parameters():
                    parameter.add_(parameter.grad, alpha=-.025)
            self.assertLess(layer(x).square().mean().item(), initial.item())


class Partition(KernelCase):
    def compare_plan(self, policy, op, values):
        plan = policy.plan(self.session, op, **values)
        self.assertGreater(plan.calls, 1)
        self.assertEqual(plan.calls, sum(cost.count for cost in plan.costs))
        self.assertEqual(plan.peak_device, 0)
        self.assertGreater(plan.staged_outputs, 0)
        self.assertGreater(plan.staged_inputs, 0)

        def reference(**kw):
            return op(self.session, **kw)

        def split(**kw):
            return policy(self.session, op, **kw)

        begin = self.session.stats()
        self.compare(values, reference, split)
        done = self.session.stats()
        self.assertEqual(done["completed"] - begin["completed"], 2 + plan.calls * 2)
        full_in = (op.estimate(self.session, **values).inputs
                   + op.estimate(self.session, **values, gradients=()).inputs)
        self.assertEqual(done["input_bytes"] - begin["input_bytes"], full_in + plan.staged_inputs)

    def test_overlapping_halos(self):
        op = Convolution(padding="same_lower", groups=2, stride=(2, 1), dilation=(2, 1),
                         activation="silu", algorithm="lowered", layout="channels_last")
        policy = Tiles(batch=2, outputs_per_group=2, spatial=(2, 3))
        values = dict(x=sample(3, 5, 5, 4), weight=sample(6, 2, 3, 2), bias=sample(6),
                      residual=sample(3, 3, 5, 6), gain=sample(6), enabled=torch.rand(3, 3, 5) > .4)
        self.compare_plan(policy, op, values)

    def test_transposed(self):
        for policy in (Tiles(groups=2), Tiles(outputs_per_group=2)):
            op = Convolution(groups=3, transpose=True, stride=2, output_padding=1, padding=1,
                             boundary="reflect", activation="gelu")
            values = dict(x=sample(2, 6, 4), weight=sample(6, 3, 3), bias=sample(9))
            self.compare_plan(policy, op, values)

    def test_mixed_precision(self):
        op = Convolution(groups=2, padding=1)
        policy = Tiles(spatial=2, batch=1)
        with torch.no_grad():
            x = sample(2, 4, 5).bfloat16().requires_grad_()
            weight = sample(6, 2, 3).bfloat16().requires_grad_()
            inference = policy.plan(self.session, op, x, weight)
            self.assertTrue(all(item.backward is None for item in inference.costs))
        self.compare_plan(policy, op, dict(x=x, weight=weight))

    def test_budget(self):
        op = Convolution(algorithm="indexed", padding="same")
        values = dict(x=sample(2, 3, 12, 12), weight=sample(4, 3, 3, 3))
        cost = op.estimate(self.session, **values).staging
        with Session(self.session.library, budget=Budget(staging_bytes=cost // 3)) as other:
            with self.assertRaises(ResourceError):
                Tiles(adaptive=False)(other, op, **values)
            with self.assertRaises(ResourceError):
                Tiles(max_calls=1)(other, op, **values)
            policy = Tiles()
            plan = policy.plan(other, op, **values)
            self.assertEqual(other.stats()["attempted"], 0)
            self.assertLessEqual(plan.peak_staging, cost // 3)
            trial = policy(other, op, **values)
            trial.sum().backward()
            self.check_close(trial, op(self.session, **values))
            self.assertEqual(plan.peak_staging, other.stats()["peak_staging"])

    def test_invalid_split(self):
        args = sample(1, 2, 4), sample(2, 2, 3)
        for op in (Convolution(boundary="circular"), Convolution(transpose=True), Convolution(padding=4)):
            with self.assertRaises(ValueError):
                Tiles(spatial=1).plan(self.session, op, *args)
        with self.assertRaises(ValueError):
            Tiles().plan(self.session, Convolution(), *args, gradients=("residual",))
        with self.assertRaises(ValueError):
            Tiles().plan(self.session, Convolution(), *args, gradients=("x", "x"))
        with self.assertRaises(ResourceError):
            Tiles(spatial=1, max_calls=1).plan(self.session, Convolution(), *args)
        self.assertEqual(self.session.stats()["attempted"], 0)
