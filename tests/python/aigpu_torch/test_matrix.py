# SPDX-License-Identifier: Apache-2.0
from itertools import product

import torch
import torch.nn.functional as F
from device_case import DeviceCase


class Matrix(DeviceCase):
    def setUp(self):
        super().setUp()
        torch.manual_seed(7283)

    def close(self, value, reference):
        self.assertEqual(value.device, torch.device("aigpu:0"))
        tolerance = {
            torch.bfloat16: (.016, .016), torch.float16: (.002, .002),
            torch.float32: (2e-5, 5e-6), torch.float64: (1e-12, 1e-14)
        }
        rtol, atol = tolerance.get(reference.dtype, (0, 0))
        torch.testing.assert_close(value.detach().cpu(), reference, rtol=rtol, atol=atol)

    def test_matrix_orders_and_formats(self):
        for dtype, (m, n, k), lt, rt in product(
                (torch.float16, torch.bfloat16, torch.float32, torch.float64),
                ((1, 1, 1), (1, 18, 3), (13, 1, 9), (3, 4, 5), (4, 37, 10), (2, 7, 33)),
                (False, True), (False, True)):
            with self.subTest(dtype=dtype, shape=(m, n, k), transpose=(lt, rt)):
                left = (torch.randn(k, m).t() if lt else torch.randn(m, k)).to(dtype)
                right = (torch.randn(n, k).t() if rt else torch.randn(k, n)).to(dtype)
                got = left.to("aigpu") @ right.to("aigpu")
                self.close(got, left @ right)
        self.assertEqual(self.api.counters()["blas.products"], 72)
        self.assertEqual(self.api.counters()["aten.matrix"], 24)

    def test_strides_and_fused_residual(self):
        a = torch.randn(6, 16)
        b = torch.randn(8, 18)
        for beta, shape in product((0., 1., -.4), ((), (6,), (1, 6), (3, 1), (3, 6))):
            c = torch.randn(shape)
            x = a.to("aigpu")[1::2, ::2]
            y = b.to("aigpu")[:, 1::3]
            expected = torch.addmm(c, a[1::2, ::2], b[:, 1::3], beta=beta, alpha=-.83)
            output = torch.addmm(c.to("aigpu"), x, y, beta=beta, alpha=-.83)
            self.close(output, expected)
            other = torch.empty(6, 3, device="aigpu").t()
            result = torch.addmm(c.to("aigpu"), x, y, out=other, beta=beta, alpha=-.83)
            self.assertIs(result, other)
            self.assertEqual(result.stride(), (1, 3))
            self.close(result, expected)
        self.assertEqual(self.api.counters()["blas.epilogue"], 20)

    def test_in_place_and_out(self):
        a = torch.randn(5, 7)
        b = torch.randn(7, 3)
        c = torch.randn(5, 3)
        x, y, z = (t.to("aigpu") for t in (a, b, c))
        expected = c + a @ b
        self.assertIs(z.addmm_(x, y), z)
        self.close(z, expected)
        out = torch.empty(0, device="aigpu")
        torch.mm(x, y, out=out)
        self.close(out, a @ b)
        small = z[0].clone()
        with self.assertRaises(RuntimeError):
            small.addmm_(x, y)
        self.close(small, expected[0])
        bad = x.clone()
        bad[0, 1] = float("nan")
        with self.assertRaisesRegex(RuntimeError, "nonfinite"):
            torch.addmm(z, bad, y, out=z)
        self.close(z, expected)

    def test_batched_and_broadcast(self):
        a = torch.randn(1, 3, 5)
        b = torch.randn(4, 7, 5).transpose(1, 2)
        c = torch.randn(7)
        x, y, z = (t.to("aigpu") for t in (a, b, c))
        self.close(torch.matmul(x, y), torch.matmul(a, b))
        batch = torch.baddbmm(z, x.expand(4, 3, 5), y, alpha=-.5, beta=.8)
        self.close(batch, torch.baddbmm(c, a.expand(4, 3, 5), b, alpha=-.5, beta=.8))
        torch.bmm(x.expand(4, 3, 5), y, out=batch)
        self.close(batch, torch.matmul(a, b))
        self.assertGreaterEqual(self.api.counters()["blas.products"], 8)

    def test_empty_and_integral(self):
        for m, n, k in ((0, 0, 0), (1, 3, 0), (3, 0, 5), (0, 8, 1)):
            a, b, c = torch.randn(m, k), torch.randn(k, n), torch.randn(n)
            x, y, z = (v.to("aigpu") for v in (a, b, c))
            self.close(x @ y, a @ b)
            self.close(torch.addmm(z, x, y, beta=-.5), torch.addmm(c, a, b, beta=-.5))
        a = torch.arange(15, dtype=torch.int32).reshape(3, 5)
        self.close(a.to("aigpu") @ a.t().to("aigpu"), a @ a.t())

    def test_shape_and_device_rejection(self):
        x = torch.randn(2, 3, device="aigpu")
        for bad in (x, x.t().to("aigpu:1"), x.t().cpu(), x.t().double(), x.t().unsqueeze(0)):
            with self.assertRaises(RuntimeError):
                torch.mm(x, bad)
        with self.assertRaises(RuntimeError):
            torch.bmm(x.expand(2, 2, 3), x.t().expand(1, 3, 2))
        with self.assertRaises(RuntimeError):
            torch.addmm(torch.zeros(3, device="aigpu"), x, x.t())

    def test_vector_products(self):
        a = torch.randn(3, 8)
        b = torch.randn(8)
        c = torch.randn(3)
        x, y, z = (t.to("aigpu") for t in (a, b, c))
        self.close(x @ y, a @ b)
        self.close(torch.dot(y, y), b.dot(b))
        self.close(torch.addmv(z, x, y), torch.addmv(c, a, b))
        self.close(torch.addmv(z[0], x, y), torch.addmv(c[0], a, b))

    def test_linear_backward(self):
        for dtype in (torch.float32, torch.float16, torch.bfloat16, torch.float64):
            a = torch.randn((2, 4, 7), dtype=dtype, requires_grad=True)
            w = torch.randn((11, 7), dtype=dtype, requires_grad=True)
            b = torch.randn(11, dtype=dtype, requires_grad=True)
            weights = torch.randn(2, 4, 11, dtype=dtype)
            x, y, z = (t.detach().to("aigpu").requires_grad_() for t in (a, w, b))
            result = F.linear(x, y, z)
            reference = F.linear(a, w, b)
            self.close(result, reference.detach())
            result.backward(weights.to("aigpu"))
            reference.backward(weights)
            for gpu, cpu in zip((x, y, z), (a, w, b)):
                self.close(gpu.grad, cpu.grad)
        self.assertGreaterEqual(self.api.counters()["blas.products"], 9)

    def test_half_overflow_uses_ieee(self):
        a = torch.full((2, 3), 200., device="aigpu", dtype=torch.float16)
        self.assertTrue(torch.isposinf((a @ a.t()).cpu()).all())
