# SPDX-License-Identifier: Apache-2.0
"""Check compiled channel reductions, saved statistics and functional updates."""

from __future__ import annotations

import copy
import unittest

import torch
from torch import nn
from torch.fx.experimental.proxy_tensor import make_fx

from aigpu_cc import ArithmeticFault
from aigpu_torch.fx import Backend, Unsupported, capture
from aigpu_torch.fx.types import EmptyStats

from fx_roundtrip import run
from fx_spatial_roundtrip import exercise


class Spatial(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(956)
        self.backend = Backend.reference()
        self.addCleanup(self.backend.close)
        self.addCleanup(torch._dynamo.reset)

    def pair(self, model, shape):
        x = torch.randn(shape, requires_grad=True)
        result = run(self.backend, model, (x,))
        self.assertIn("input0", result["gradients"])
        self.assertLess(result["output"], .0001)
        return result

    def direct(self, function, *args, phase="inference"):
        graph = make_fx(function)(*args)
        return self.backend.lower(graph, args, phase=phase)

    def test_residual(self):
        result = exercise(self.backend)
        self.assertEqual(result["errors"]["batch.num_batches_tracked"], 0.)
        self.assertEqual(len(self.backend.compilations), 3)

    def test_signal_group_norm(self):
        self.pair(nn.GroupNorm(2, 4, eps=.01), (1, 4, 7))

    def test_group_affine_optional(self):
        self.pair(nn.GroupNorm(4, 4, affine=False), (2, 4, 3, 3, 5))

    def test_group_channels_last(self):
        x = torch.randn(2, 4, 2, 3).to(memory_format=torch.channels_last)
        model = nn.GroupNorm(2, 4)
        y = self.backend.compile(model)(x.requires_grad_())
        expected = model(x)
        torch.testing.assert_close(y, expected)
        self.assertEqual(y.stride(), expected.stride())
        dy = torch.randn_like(y)
        torch.testing.assert_close(torch.autograd.grad(y, x, dy), torch.autograd.grad(expected, x, dy))

    def test_mixed_group_statistics(self):
        def stats(x, weight, bias):
            return torch.ops.aten.native_group_norm(x, weight, bias, 2, 4, 6, 2, .0001)

        w = torch.rand(4)
        b = torch.randn(4)
        for dtype in (torch.bfloat16, torch.float16):
            with self.subTest(dtype=dtype):
                x = torch.randn(2, 4, 2, 3).to(dtype)
                fn = self.direct(stats, x, w, b)
                y, mean, inv = fn(x, w, b)
                self.assertEqual(mean.dtype, torch.float32)
                self.assertEqual(inv.dtype, torch.float32)
                self.assertEqual(y.dtype, dtype)
                torch.testing.assert_close((y, mean, inv), stats(x, w, b))

    def test_zero_variance_group(self):
        x = torch.full((2, 4, 2), 42., requires_grad=True)
        layer = nn.GroupNorm(2, 4, eps=.1)
        run(self.backend, layer, (x,))

    def test_mixed_bias_only_batch(self):
        def operation(x, bias):
            return torch.ops.aten._native_batch_norm_legit.no_stats(
                x, None, bias, True, .1, 1.e-5)

        def adjoint(dy, x, mean, inv):
            return torch.ops.aten.native_batch_norm_backward(
                dy, x, None, None, None, mean, inv, True, 1.e-5, [True, False, True])

        for dtype in (torch.float16, torch.bfloat16):
            torch._dynamo.reset()
            x = torch.randn(2, 4, 5).to(dtype).requires_grad_()
            bias = torch.randn(4, requires_grad=True)
            expected = operation(x, bias)
            dy = torch.randn_like(x)
            gradients = torch.autograd.grad(expected[0], (x, bias), dy)
            actual = self.direct(operation, x, bias)(x, bias)
            torch.testing.assert_close(actual, expected)
            inputs = (dy, x, *actual[1:])
            dx, dw, db = self.direct(adjoint, *inputs, phase="backward")(*inputs)
            self.assertIsNone(dw)
            torch.testing.assert_close((dx, db), gradients)

    def test_reduced_precision_compiled_training(self):
        for dtype in (torch.float16, torch.bfloat16):
            for module in (nn.BatchNorm1d(4, track_running_stats=False), nn.GroupNorm(2, 4)):
                torch._dynamo.reset()
                module.to(dtype)
                reference = copy.deepcopy(module)
                x = torch.randn(2, 4, 5).to(dtype).requires_grad_()
                dy = torch.randn_like(x)
                result = self.backend.compile(module)(x)
                oracle = reference(x)
                want = torch.autograd.grad(oracle, (x, *reference.parameters()), dy)
                got = torch.autograd.grad(result, (x, *module.parameters()), dy)
                bound = 4 * torch.finfo(dtype).eps
                torch.testing.assert_close((result, got), (oracle, want), atol=bound, rtol=bound)

    def test_mismatched_aot_storage_does_not_change_buffers(self):
        model = nn.BatchNorm1d(4).half()
        original = copy.deepcopy(model.state_dict())
        x = torch.randn(2, 4, 5).half().requires_grad_()
        # This release of PyTorch traces updated running state as
        # FP32 even for FP16 buffers. Fail at capture on that mismatch.
        with self.assertRaisesRegex(torch._dynamo.exc.BackendCompilerFailed, "captured .*torch.float32"):
            self.backend.compile(model)(x)
        torch.testing.assert_close(model.state_dict(), original)

    def test_small_batch_1d(self):
        self.pair(nn.BatchNorm1d(2, affine=False), (3, 2))
        self.pair(nn.BatchNorm1d(2, affine=False, track_running_stats=False), (2, 2, 3))

    def test_without_tracking(self):
        for training in (False, True):
            module = nn.BatchNorm3d(3, track_running_stats=False).train(training)
            self.pair(module, (2, 3, 2, 3, 2))

    def test_batch_evaluation_backward(self):
        layer = nn.BatchNorm2d(4).eval()
        layer.running_mean.normal_()
        layer.running_var.uniform_(.1, 2.)
        self.pair(layer, (2, 4, 3, 2))
        forward, backward = self.backend.compilations
        saved = [r for r in forward.program.returned if isinstance(r, EmptyStats)]
        self.assertEqual(len(saved), 2)
        self.assertNotEqual(*saved)
        self.assertEqual(sum(isinstance(port, EmptyStats) for port in backward.program.ports), 2)
        self.assertEqual(layer.num_batches_tracked.item(), 0)

    def test_batch_native_evaluation_stats(self):
        def normalize(x, m, v):
            y, a, b = torch.ops.aten._native_batch_norm_legit_no_training(
                x, None, None, m, v, .1, 1.e-5)
            return y, a, b, b

        args = torch.randn(2, 3), torch.randn(3), torch.rand(3)
        fn = self.direct(normalize, *args)
        y, a, b, again = fn(*args)
        torch.testing.assert_close((y, a, b, again), normalize(*args))
        self.assertIs(b, again)
        self.assertIsNot(a, b)
        self.assertEqual(a.numel(), 0)
        self.assertIsNot(fn(*args)[1], a)

    def test_batch_state_updates(self):
        for momentum in (0., .25, 1.):
            with self.subTest(momentum=momentum):
                torch._dynamo.reset()
                module = nn.BatchNorm1d(3, momentum=momentum)
                module.running_var.uniform_(.1, 1.2)
                module.running_mean.normal_()
                oracle = copy.deepcopy(module)
                fn = self.backend.compile(module)
                with torch.no_grad():
                    for step in range(4):
                        x = torch.randn(4, 3)
                        torch.testing.assert_close(fn(x), oracle(x))
                        torch.testing.assert_close(module.running_mean, oracle.running_mean)
                        torch.testing.assert_close(module.running_var, oracle.running_var)
                        self.assertEqual(module.num_batches_tracked.item(), step + 1)

    def test_functional_state_independent(self):
        def operation(x, w, b, mean, variance):
            return torch.ops.aten._native_batch_norm_legit_functional(
                x, w, b, mean, variance, True, .5, .01)

        args = torch.randn(2, 4, 5), torch.rand(4), torch.rand(4), torch.randn(4), torch.rand(4)
        expected = operation(*args)
        before = [v.clone() for v in args]
        fn = self.direct(operation, *args)
        result = fn(*args)
        torch.testing.assert_close(result, expected)
        result[3].zero_()
        result[4].zero_()
        torch.testing.assert_close(list(args), before)
        torch.testing.assert_close(fn(*args), expected)

    def test_selective_group_backward(self):
        def operation(g, x, w, m, s):
            return torch.ops.aten.native_group_norm_backward(
                g, x, m, s, w, 2, 4, 3, 2, [False, True, False])

        x = torch.randn(2, 4, 3)
        weight = torch.randn(4)
        _, m, s = torch.ops.aten.native_group_norm(x, weight, None, 2, 4, 3, 2, .1)
        args = torch.randn_like(x), x, weight, m, s
        result = self.direct(operation, *args, phase="backward")(*args)
        torch.testing.assert_close(result, operation(*args))
        self.assertIsNone(result[0])
        self.assertIsNone(result[2])

    def test_limits_on_counters(self):
        original = torch.tensor(3)
        increment = self.direct(lambda n: n + 1, original)
        self.assertEqual(increment(original).item(), 4)
        self.assertEqual(increment(original).dtype, torch.long)
        with self.assertRaises((ArithmeticFault, ValueError)):
            increment(torch.tensor((1 << 31) - 1))
        with self.assertRaisesRegex(Unsupported, "signed i32"):
            increment(torch.tensor(1 << 31))
        with self.assertRaises(Unsupported):
            self.direct(lambda n: n + 2, original)
        with self.assertRaises(Unsupported):
            self.direct(lambda n: n + 1, torch.tensor([3]))

    def test_counter_failure_transaction(self):
        module = nn.BatchNorm1d(2)
        module.num_batches_tracked.fill_((1 << 31) - 1)
        expected = copy.deepcopy(module.state_dict())
        with self.assertRaises((ArithmeticFault, ValueError)):
            self.backend.compile(module)(torch.randn(3, 2))
        torch.testing.assert_close(module.state_dict(), expected)

    def test_reject_stateful_operations(self):
        x = torch.randn(2, 3, 4)
        mean = torch.zeros(3)
        variance = torch.ones(3)

        def unfunctionalized(t, m, v):
            return torch.ops.aten.native_batch_norm(t, None, None, m, v, True, .1, .01)

        # make_fx selects a mutable overload, rejected by the schema
        # binder. The alias-free native schema needs a separate guard.
        traced = make_fx(unfunctionalized)(x, mean, variance)
        with self.assertRaisesRegex(Unsupported, "mutable"):
            capture(traced, (x, mean, variance))
        node = next(n for n in traced.graph.nodes if n.op == "call_function")
        node.target = torch.ops.aten.native_batch_norm.default
        with self.assertRaisesRegex(Unsupported, "functionalize"):
            capture(traced, (x, mean, variance))

    def test_guard_empty_inputs(self):
        x = torch.empty(0)
        # Only backward placeholders can carry an empty statistic.
        with self.assertRaises(Unsupported):
            capture(make_fx(torch.sin)(x), (x,))
        with self.assertRaisesRegex(Unsupported, "empty saved statistics"):
            capture(make_fx(torch.sin)(x), (x,), phase="backward")

    def test_export_group_and_batch(self):
        model = nn.Sequential(nn.Conv2d(3, 4, 2), nn.BatchNorm2d(4), nn.SiLU(), nn.GroupNorm(2, 4))
        model.eval()
        other = copy.deepcopy(model)
        other[1].running_var.uniform_(.2, 1.8)
        other[1].running_mean.normal_()
        x = torch.randn(1, 3, 4, 4)
        with torch.no_grad():
            fn = self.backend.exported(torch.export.export(model, (x,)))
            torch.testing.assert_close(fn(x), model(x))
            fn.rebind(other.state_dict())
            torch.testing.assert_close(fn(x), other(x))

    def test_reject_zero_epsilon(self):
        module = nn.GroupNorm(2, 4, eps=0.)
        x = torch.randn(2, 4, 5)
        with self.assertRaisesRegex(Unsupported, "epsilon"):
            self.backend.exported(torch.export.export(module, (x,)))
