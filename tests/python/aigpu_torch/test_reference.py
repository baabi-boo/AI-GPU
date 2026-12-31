# SPDX-License-Identifier: Apache-2.0
import math

import torch
import torch.nn.functional as F
from device_case import DeviceCase


class Reference(DeviceCase):
    def setUp(self):
        super().setUp()
        torch.manual_seed(997)

    def compare(self, output, expected):
        if isinstance(expected, torch.Tensor):
            self.assertEqual(output.device, torch.device("aigpu:0"))
            torch.testing.assert_close(output.detach().cpu(), expected, equal_nan=True)
        elif isinstance(expected, tuple):
            self.assertEqual(len(output), len(expected))
            for x, y in zip(output, expected):
                self.compare(x, y)
        else:
            self.assertEqual(output, expected)

    def pair(self, operation, *inputs):
        reference = operation(*inputs)
        actual = operation(*(x.to("aigpu") for x in inputs))
        self.compare(actual, reference)

    def test_registration_and_missing_operator(self):
        available = self.api.reference_operators()
        self.assertEqual(len(available), len(set(available)))
        for name in available:
            op, _, key = name.partition(".")
            schema = torch._C._dispatch_find_schema_or_throw("aten::" + op, key).schema()
            self.assertTrue(torch._C._dispatch_has_kernel_for_dispatch_key("aten::" + name, "PrivateUse1"))
            self.assertTrue(torch._C._dispatch_has_computed_kernel_for_dispatch_key("aten::" + name, "CPU"))
            self.assertFalse(any(x.alias_info and not x.alias_info.is_write for x in schema.returns))
        with self.assertRaises(NotImplementedError):
            torch.special.i0e(torch.ones(2, device="aigpu"))
        self.assertNotIn("aten::special_i0e", self.api.counters())

    def test_multiply_into_gradient_buffer(self):
        x = torch.arange(12, dtype=torch.float32).reshape(3, 4)
        tensor = x.to("aigpu")
        target = torch.empty((4, 3), device="aigpu").T
        before = target._version
        result = torch.mul(tensor, torch.tensor(2.), out=target)
        self.assertIs(result, target)
        self.assertGreater(target._version, before)
        self.compare(target, x * 2)
        torch.ops.aten.mul.Scalar_out(tensor, .5, out=target)
        self.compare(target, x * .5)
        torch.ops.aten.mul.out(tensor, tensor, out=tensor)
        self.compare(tensor, x.square())
        empty = torch.empty(0, device="aigpu")
        torch.ops.aten.mul.Scalar_out(tensor, -1., out=empty)
        self.compare(empty, -x.square())
        with self.assertRaises(RuntimeError):
            torch.mul(tensor[:-1], tensor[:-1], out=tensor[1:])
        with self.assertRaises(RuntimeError):
            torch.mul(tensor, tensor, out=tensor[:1].expand_as(tensor))
        self.compare(tensor, x.square())

    def test_unary(self):
        tensor = torch.linspace(.1, .9, 11).reshape(1, 11)
        for name in ("reciprocal", "neg", "abs", "sign", "sgn", "ceil", "trunc", "floor", "round",
                     "frac", "sqrt", "rsqrt", "exp", "expm1", "exp2", "log", "log1p", "log2", "log10",
                     "sin", "cos", "tan", "tanh", "asin", "acos", "atan", "sinh", "cosh", "asinh",
                     "acosh", "atanh", "erf", "erfc", "erfinv", "sigmoid", "logical_not",
                     "isnan", "isinf", "nan_to_num", "nonzero", "tril", "triu"):
            with self.subTest(name=name):
                self.pair(getattr(torch, name), tensor)
                if name + "_" in self.api.reference_operators():
                    x = tensor.to("aigpu")
                    updated = getattr(x, name + "_")()
                    self.assertIs(updated, x)
                    self.compare(x, getattr(tensor.clone(), name + "_")())
        self.pair(lambda x: x.clamp(.25, .65), tensor)
        self.pair(lambda x: x.round(decimals=1), tensor)

    def test_binary_and_scalar(self):
        x = torch.linspace(.02, .98, 15).view(5, 3).t()
        y = torch.arange(1., 6.)
        for name in ("add", "sub", "rsub", "mul", "div", "pow", "floor_divide", "remainder", "fmod",
                     "eq", "ne", "gt", "ge", "lt", "le", "atan2", "maximum", "minimum", "fmin", "fmax",
                     "logical_or", "logical_and", "logical_xor"):
            with self.subTest(name=name):
                function = getattr(torch, name)
                self.pair(function, x, y)
                if name + ".Scalar" in self.api.reference_operators():
                    self.pair(lambda value: function(value, .5), x)
        for op in ("bitwise_and", "bitwise_or", "bitwise_xor"):
            self.pair(getattr(torch, op), x.mul(12).int(), y.int())
        self.pair(torch.bitwise_not, y.int())
        self.pair(lambda x: 3 % x, y)
        self.pair(lambda x: 3 ** x, y)
        self.pair(lambda x: x ** 2.5, y)
        self.pair(lambda x: torch.div(x, .4, rounding_mode="floor"), y)
        self.pair(lambda x: x + torch.tensor(2.), y)
        self.pair(lambda x, y: x.addcmul(y, x, value=-.7), x, y)
        self.pair(lambda x, y: x.addcdiv(y, x, value=.8), x, y)
        self.pair(lambda x, y: x.lerp(y, x), x, y)
        self.pair(lambda x, y: torch.where(x > .4, x, y), x, y)

    def test_reducers_and_multiple_results(self):
        x = torch.randn(4, 5, 7).transpose(0, 1)
        for name in ("mean", "sum", "prod", "var", "std", "std_mean", "var_mean", "argmax", "argmin",
                     "max", "min", "amin", "amax", "any", "all", "median", "count_nonzero"):
            with self.subTest(name=name):
                self.pair(getattr(torch, name), x)
                self.pair(lambda y: getattr(torch, name)(y, dim=1), x)
        for op in (lambda x: torch.sort(x, dim=1, stable=True), lambda x: x.sort(dim=1),
                   lambda x: x.topk(2, dim=2), lambda x: x.kthvalue(2, dim=1),
                   lambda x: torch.mode(x), lambda x: torch.aminmax(x, dim=-2),
                   lambda x: torch.linalg.vector_norm(x, dim=0), lambda x: x.mean(dim=(0, 2)),
                   lambda x: x.any(dim=(0, 2)), lambda x: x.all(dim=(1, 2)),
                   lambda x: x.sum((0, 1), keepdim=True), lambda x: torch.logsumexp(x, 1)):
            self.pair(op, x)
        for name in ("cumsum", "cumprod", "cummax", "cummin", "logcumsumexp"):
            self.pair(lambda y: getattr(torch, name)(y, 0), x)

    def test_indexing_and_sequence_inputs(self):
        x = torch.arange(24.).reshape(4, 6)
        y = torch.tensor([3, 2, 2, 0, 1])
        z = torch.arange(5)
        for op in (lambda x, y, z: x[y, z], lambda x, y, z: x[y.cpu(), :],
                   lambda x, y, z: torch.index_select(x, 0, y),
                   lambda x, y, z: torch.take(x.t(), z), lambda x, y, z: x.gather(0, y[:, None]),
                   lambda x, y, z: torch.stack([x, -x], 1), lambda x, y, z: torch.cat([x, x.t()[:4]], 1),
                   lambda x, y, z: x.repeat(2, 3), lambda x, y, z: x.roll(3, 0),
                   lambda x, y, z: x.flip((0, 1)), lambda x, y, z: x.masked_select(x > 9),
                   lambda x, y, z: x.masked_fill(x < 5, 42), lambda x, y, z: x[x > 7],
                   lambda x, y, z: x.scatter_add(0, y[:, None], x.repeat(2, 1))):
            self.pair(op, x, y, z)
        v = x.to("aigpu")
        v[1:3, 1:3].add_(10)
        x[1:3, 1:3].add_(10)
        v[y[:2], z[:2]] = -4.
        x[y[:2], z[:2]] = -4.
        self.compare(v, x)
        self.assertIn("aten::index.Tensor", self.api.counters())

    def test_failed_mutations_and_cross_device(self):
        a = torch.ones(4, 5)
        x = a.to("aigpu")
        with self.assertRaises(RuntimeError):
            x.add_(x.to("aigpu:1"))
        with self.assertRaises(RuntimeError):
            x.add_(a)
        with self.assertRaises(RuntimeError):
            x.add_(torch.ones(5, 5, device="aigpu"))
        with self.assertRaises(RuntimeError):
            x[1:].mul_(x[:-1])
        with self.assertRaises(RuntimeError):
            x.scatter_(0, torch.tensor([[0, 2, 9]], device="aigpu"), -1.)
        with self.assertRaises(RuntimeError):
            torch.cat([x, x.to("aigpu:1")])
        self.compare(x, a)
        x.add_(x)
        self.compare(x, a * 2)

    def test_factories(self):
        self.same_data(torch.eye(4, 6, device="aigpu"), torch.eye(4, 6))
        self.same_data(torch.arange(7, -3, -2, device="aigpu"), torch.arange(7, -3, -2))
        self.same_data(torch.linspace(0., math.pi, 5, device="aigpu"), torch.linspace(0., math.pi, 5))
        out = torch.empty(0, device="aigpu")
        torch.arange(5, out=out)
        self.same_data(out, torch.arange(5.))
        with self.api.device(1):
            a = torch.eye(2, device="aigpu")
            self.assertEqual(a.device.index, 1)
            self.assertEqual((a + a).device.index, 1)
            self.assertIn("aten::add.Tensor", self.api.counters())

    def test_autograd_networks(self):
        for fn in (lambda a, b: F.cross_entropy(a, b),
                   lambda a, b: F.mse_loss(a, a.detach().roll(-1, 1)),
                   lambda a, b: F.smooth_l1_loss(a, a.detach().roll(-1, 1)),
                   lambda a, b: F.layer_norm(a, (7,)).abs().mean(),
                   lambda a, b: F.rms_norm(a, (7,)).sum(),
                   lambda a, b: F.group_norm(a.unsqueeze(2), 1).sin().sum(),
                   lambda a, b: F.embedding(b, a).cos().sum(),
                   lambda a, b: (F.softmax(a, 1) * a).sum(),
                   lambda a, b: F.softplus(a).sum(),
                   lambda a, b: F.binary_cross_entropy(a.sigmoid(), a.detach().sigmoid())):
            x = torch.randn(5, 7, requires_grad=True)
            target = torch.tensor([3, 2, 1, 1, 4])
            uploaded = x.detach().to("aigpu").requires_grad_()
            actual = fn(uploaded, target.to("aigpu"))
            expected = fn(x, target)
            self.compare(actual, expected.detach())
            actual.backward()
            expected.backward()
            self.compare(uploaded.grad, x.grad)

    def test_composite_grouped_attention(self):
        for heads, kv_heads, causal in ((3, 3, True), (4, 2, False), (4, 1, True)):
            query = torch.randn(2, heads, 3, 4, requires_grad=True)
            key = torch.randn(2, kv_heads, 5, 4, requires_grad=True)
            value = torch.randn(2, kv_heads, 5, 7, requires_grad=True)
            host = (query, key, value)
            uploaded = tuple(t.detach().to("aigpu").requires_grad_() for t in host)
            actual = F.scaled_dot_product_attention(*uploaded, is_causal=causal,
                                                     enable_gqa=heads != kv_heads)
            repeats = heads // kv_heads
            k = key.repeat_interleave(repeats, dim=1)
            v = value.repeat_interleave(repeats, dim=1)
            logits = query @ k.transpose(-2, -1) / 2
            if causal:
                mask = torch.ones(3, 5, dtype=torch.bool).tril()
                logits = logits.masked_fill(~mask, -torch.inf)
            expected = logits.softmax(-1) @ v
            torch.testing.assert_close(actual.cpu(), expected, atol=2e-6, rtol=2e-5)
            seed = torch.randn_like(expected)
            actual.backward(seed.to("aigpu"))
            expected.backward(seed)
            for x, y in zip(uploaded, host, strict=True):
                torch.testing.assert_close(x.grad.cpu(), y.grad, atol=3e-6, rtol=2e-5)
        self.assertGreaterEqual(self.api.counters()["blas.bmm"], 18)
        self.assertEqual(self.api.counters()["aten::_safe_softmax"], 3)
