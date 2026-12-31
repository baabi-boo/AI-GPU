# SPDX-License-Identifier: Apache-2.0
from copy import deepcopy

import torch
from torch import nn
import torch.nn.functional as F
from device_case import DeviceCase


class MixedPrecision(DeviceCase):
    def setUp(self):
        super().setUp()
        torch.manual_seed(718)

    def test_dispatch_and_promotion(self):
        for dtype in self.api.get_amp_supported_dtype():
            x = torch.randn((4, 5), device="aigpu", requires_grad=True)
            w = torch.randn((3, 5), device="aigpu", requires_grad=True)
            with torch.autocast("aigpu", dtype=dtype):
                self.assertTrue(torch.is_autocast_enabled("aigpu"))
                value = F.linear(x, w)
                self.assertEqual(value.dtype, dtype)
                logits = F.gelu(value)
                self.assertEqual(logits.dtype, dtype)
                self.assertEqual(logits.sum().dtype, torch.float32)
                self.assertEqual(logits.sum(dtype=torch.float64).dtype, torch.float64)
                self.assertEqual(logits.softmax(-1).dtype, torch.float32)
                self.assertEqual(F.layer_norm(logits, (3,)).dtype, torch.float32)
                with torch.autocast("aigpu", enabled=False):
                    self.assertEqual(F.linear(x, w).dtype, torch.float32)
                targets = torch.tensor([0, 2, 1, 0], device="aigpu")
                loss = F.cross_entropy(logits, targets)
                self.assertEqual(loss.dtype, torch.float32)
            self.assertFalse(torch.is_autocast_enabled("aigpu"))
            loss.backward()
            self.assertEqual(x.grad.dtype, torch.float32)
            self.assertTrue(torch.isfinite(w.grad).all().item())

    def test_unscale_bucket(self):
        found = torch.zeros((), device="aigpu")
        inverse = torch.tensor(.25, device="aigpu")
        x = torch.arange(12., device="aigpu").reshape(3, 4)
        y = x.clone().t()
        torch._amp_foreach_non_finite_check_and_unscale_([x[0], x[1:], y], found, inverse)
        self.same_data(x, torch.arange(12.).reshape(3, 4) / 4)
        self.same_data(y, x.cpu().t())
        self.assertEqual(found.item(), 0)
        for value in (float("nan"), float("-inf"), float("inf")):
            found.zero_()
            x[0].fill_(value)
            torch._amp_foreach_non_finite_check_and_unscale_([x], found, inverse)
            self.assertEqual(found.item(), 1)
        self.assertEqual(self.api.counters()["amp.unscale"], 6)
        self.assertEqual(self.api.counters()["amp.nonfinite"], 3)

    def test_reject_invalid_bucket_before_mutating(self):
        x = torch.ones(4, 5, device="aigpu")
        flag = torch.zeros(1, device="aigpu")
        inverse = torch.tensor(.5, device="aigpu")
        for invalid in (x[1:], x.to("aigpu:1"), x.to(torch.int32), flag, inverse, x[1].expand(4, 5)):
            with self.assertRaises(RuntimeError):
                torch._amp_foreach_non_finite_check_and_unscale_([x, invalid], flag, inverse)
            self.same_data(x, torch.ones(4, 5))
        count = torch.zeros(1, dtype=torch.int32, device="aigpu")
        with self.assertRaises(RuntimeError):
            torch._amp_update_scale_(flag, count, flag, 2., .5, 1)
        with self.assertRaises(RuntimeError):
            torch._amp_update_scale_(inverse, count, flag, 2., 1., 1)
        self.assertEqual(inverse.item(), .5)
        self.assertEqual(count.item(), 0)

    def test_partial_stride_overlap(self):
        first = torch.full((3,), 8., device="aigpu")
        second = first.clone()
        aliased = torch.as_strided(second, (2, 2), (1, 1))
        inverse = torch.tensor(.5, device="aigpu")
        flag = torch.zeros(1, device="aigpu")
        with self.assertRaises(RuntimeError):
            torch._amp_foreach_non_finite_check_and_unscale_([first, aliased], flag, inverse)
        with self.assertRaises(RuntimeError):
            aliased.normal_()
        with self.assertRaises(RuntimeError):
            aliased.add_(1)
        with self.assertRaises(RuntimeError):
            aliased.copy_(torch.ones(2, 2))
        with self.assertRaises(RuntimeError):
            torch.mm(torch.eye(2, device="aigpu"), torch.eye(2, device="aigpu"), out=aliased)
        self.same_data(first, torch.full((3,), 8.))
        self.same_data(second, torch.full((3,), 8.))
        # A strided but disjoint destination is supported.
        torch._amp_foreach_non_finite_check_and_unscale_([first, second[::2]], flag, inverse)
        self.same_data(first, torch.full((3,), 4.))
        self.same_data(second, torch.tensor([4., 8., 4.]))

    def test_optimizer_path_matches_cpu(self):
        data = torch.randn(16, 7)
        labels = ((data[:, 0] > 0).long() + (data[:, 1] > 0).long())
        for optimizer, args in ((torch.optim.SGD, {"lr": .1, "momentum": .7}),
                                (torch.optim.AdamW, {"lr": .03})):
            reference = nn.Sequential(nn.Linear(7, 9), nn.GELU(), nn.Linear(9, 3))
            model = deepcopy(reference).to("aigpu")
            cpu = optimizer(reference.parameters(), foreach=False, **args)
            gpu = optimizer(model.parameters(), foreach=False, **args)
            losses = []
            for _ in range(20):
                cpu.zero_grad(set_to_none=True)
                gpu.zero_grad(set_to_none=True)
                a = F.cross_entropy(reference(data), labels)
                b = F.cross_entropy(model(data.to("aigpu")), labels.to("aigpu"))
                a.backward()
                b.backward()
                cpu.step()
                gpu.step()
                losses.append(b.item())
                self.assertAlmostEqual(b.item(), a.item(), delta=3e-5)
            self.assertLess(losses[-1], losses[0] * .75)
            for x, y in zip(reference.parameters(), model.parameters(), strict=True):
                torch.testing.assert_close(y.detach().cpu(), x.detach(), atol=2e-5, rtol=2e-5)
        self.assertGreaterEqual(self.api.counters()["blas.products"], 200)

    def test_dynamic_scale_skips_nonfinite_step(self):
        data = torch.eye(6, device="aigpu").repeat(3, 1)
        targets = torch.tensor([0, 1, 2] * 6, device="aigpu")
        for dtype in self.api.get_amp_supported_dtype():
            net = nn.Sequential(nn.Linear(6, 9), nn.LayerNorm(9), nn.SiLU(), nn.Linear(9, 3)).to("aigpu")
            opt = torch.optim.AdamW(net.parameters(), lr=.07, foreach=False)
            scaler = torch.amp.GradScaler("aigpu", init_scale=8., growth_interval=2)
            trajectory = []
            for step in range(14):
                opt.zero_grad(set_to_none=True)
                with torch.autocast("aigpu", dtype=dtype):
                    value = net(data)
                    self.assertEqual(value.dtype, dtype)
                    loss = F.cross_entropy(value, targets)
                scaler.scale(loss).backward()
                trajectory.append(loss.item())
                if step == 3:
                    saved = [p.detach().cpu() for p in net.parameters()]
                    net[0].weight.grad[0, 0] = float("inf")
                before = scaler.get_scale()
                scaler.step(opt)
                scaler.update()
                if step == 3:
                    self.assertEqual(scaler.get_scale(), before / 2)
                    for p, old in zip(net.parameters(), saved, strict=True):
                        self.same_data(p.detach(), old)
            self.assertLess(trajectory[-1], .2 * trajectory[0])
            self.assertEqual(trajectory[3], trajectory[4])
            self.assertGreater(scaler.get_scale(), 8)
        counters = self.api.counters()
        self.assertEqual(counters["amp.nonfinite"], 2)
        self.assertEqual(counters["amp.update"], 28)
