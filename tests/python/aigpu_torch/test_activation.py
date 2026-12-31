# SPDX-License-Identifier: Apache-2.0
import torch
import torch.nn.functional as F

from device_case import DeviceCase


class Activation(DeviceCase):
    def test_derivatives(self):
        cases = [
            (F.silu, {}), (F.relu, {}), (F.hardswish, {}), (F.mish, {}),
            (F.gelu, {}), (F.gelu, {"approximate": "tanh"}),
            (F.leaky_relu, {"negative_slope": .125}), (F.leaky_relu, {"negative_slope": -.2}),
        ]
        for dtype in (torch.float32, torch.float16, torch.bfloat16, torch.float64):
            for function, arguments in cases:
                with self.subTest(function=function.__name__, dtype=dtype, arguments=arguments):
                    base = torch.tensor([
                        -22., -11., -3.1, -1.5, -.01, 0., .01, .125, .75, 1.5, 3.5, 6., 12., 20., 120.
                    ], dtype=dtype).reshape(3, 5).t().requires_grad_()
                    x = base.detach().to("aigpu").requires_grad_()
                    cpu, gpu = function(base, **arguments), function(x, **arguments)
                    seed = torch.linspace(-1., .5, 15, dtype=dtype).reshape(3, 5).t()
                    cpu.backward(seed)
                    gpu.backward(seed.to("aigpu"))
                    tol = {torch.float32: 1e-6, torch.float16: .002,
                           torch.bfloat16: .016, torch.float64: 1e-12}[dtype]
                    torch.testing.assert_close(gpu.cpu(), cpu, rtol=tol, atol=tol)
                    torch.testing.assert_close(x.grad.cpu(), base.grad, rtol=tol, atol=tol)
        totals = self.api.counters()
        self.assertEqual(totals["dnn.forward.gelu"], 6)
        self.assertEqual(totals["dnn.backward.gelu"], 6)
        self.assertEqual(totals["dnn.backward.hardswish"], 3)

    def test_strict_special_cases(self):
        for value in (float("inf"), float("-inf"), float("nan")):
            with self.assertRaisesRegex(RuntimeError, "nonfinite"):
                F.gelu(torch.tensor([0., value], device="aigpu"))
        with self.assertRaises(RuntimeError):
            F.gelu(torch.ones(5, device="aigpu"), approximate="unsupported")
        self.same_data(F.relu(torch.empty((0, 5), device="aigpu")), torch.empty((0, 5)))

    def test_hard_swish_boundaries(self):
        x = torch.tensor([-3., 3.], requires_grad=True)
        y = x.detach().to("aigpu").requires_grad_()
        F.hardswish(x).sum().backward()
        F.hardswish(y).sum().backward()
        self.same_data(y.grad, x.grad)

    def test_dropout_endpoints(self):
        x = torch.randn(7, 8, device="aigpu", requires_grad=True)
        for train, probability in ((False, .6), (True, 1.), (True, 0.)):
            y, mask = torch.native_dropout(x, probability, train)
            keep = not train or probability == 0
            self.assertEqual(y.device, mask.device)
            self.same_data(mask, torch.full((7, 8), keep))
            self.same_data(y, x.detach().cpu() if keep else torch.zeros(7, 8))
        for probability in (-1, 1.5, float("nan")):
            with self.assertRaises(RuntimeError):
                torch.native_dropout(x, probability, True)

    def test_dropout_replay_and_backward(self):
        self.api.manual_seed(123)
        x = torch.arange(1., 121., device="aigpu").view(15, 8).t().requires_grad_()
        state = self.api.get_rng_state()
        before = torch.get_rng_state()
        y, mask = torch.native_dropout(x, .5, True)
        self.assertTrue(torch.equal(before, torch.get_rng_state()))
        self.assertFalse(mask.cpu().all())
        self.assertTrue(mask.cpu().any())
        self.same_data(y, x.cpu() * mask.cpu() * 2)
        y.sum().backward()
        self.same_data(x.grad, mask.cpu().float() * 2)
        self.api.set_rng_state(state)
        self.same_data(F.dropout(x, .5, True), y.cpu())
        self.assertEqual(self.api.counters()["dnn.forward.dropout"], 2)
        self.assertEqual(self.api.counters()["dnn.backward.dropout"], 1)
