# SPDX-License-Identifier: Apache-2.0
"""Functional ATen lowering and the PyTorch compilation boundary."""

from __future__ import annotations

from dataclasses import replace
import unittest

import torch
import torch.nn.functional as F
from torch.fx.experimental.proxy_tensor import make_fx

from aigpu_cc import ArithmeticFault, InvalidIR, dumps, loads
from aigpu_cc.reference import Limits as ReferenceLimits
from aigpu_torch.fx import Backend, Limits, Unsupported, capture
from aigpu_torch.fx.types import Port, unpack

from fx_roundtrip import exercise


class CompilerCase(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(143)
        self.backend = Backend.reference()
        self.addCleanup(self.backend.close)
        self.addCleanup(torch._dynamo.reset)

    def compare(self, function, *args, atol=1.e-5, rtol=1.e-4):
        torch._dynamo.reset()
        samples = [v.detach().requires_grad_(v.is_floating_point()) for v in args]
        expected = function(*samples)
        trial = [v.detach().clone().requires_grad_(v.requires_grad) for v in samples]
        actual = self.backend.compile(function)(*trial)
        torch.testing.assert_close(actual, expected, atol=atol, rtol=rtol, equal_nan=True)
        if not expected.requires_grad:
            return
        g = torch.randn_like(expected)
        expected.backward(g)
        actual.backward(g.clone())
        for source, target in zip(samples, trial, strict=True):
            torch.testing.assert_close(target.grad, source.grad, atol=atol, rtol=rtol, equal_nan=True)

    def test_canonical_programs(self):
        comparisons = list(exercise(self.backend))
        self.assertEqual([len(c["gradients"]) for c in comparisons], [7, 3])
        self.assertEqual(self.backend.stats()["executions"], 4)
        self.assertEqual(self.backend.stats()["launches"], 0)
        for record in self.backend.compilations:
            self.assertIsNone(record.module_digest)
            self.assertEqual(loads(dumps(record.program.graph)), record.program.graph)
            self.assertTrue(record.program.digest)
        self.assertTrue(any(v.kind == "attention" for v in self.backend.compilations[2].program.graph.nodes))

    def test_shape_specialization_and_live_values(self):
        def model(x, w):
            return F.relu(x @ w + 1.)

        compiled = self.backend.compile(model)
        w = torch.randn(4, 3)
        for i in (1, 1, 2, 2, 1):
            x = torch.randn(i, 4)
            w.normal_()
            torch.testing.assert_close(compiled(x, w), model(x, w))
        self.assertEqual(self.backend.stats()["compilations"], 2)
        self.assertEqual(self.backend.stats()["executions"], 5)
        self.assertTrue(all(r.phase == "inference" for r in self.backend.invocations))

    def test_training_sequence(self):
        w = torch.randn(4, 3, requires_grad=True)
        target = w.detach().clone().requires_grad_()
        input = torch.randn(4, 4)

        def loss(x, param):
            return (x @ param).sin().square().mean()

        function = self.backend.compile(loss)
        for _ in range(4):
            prediction = function(input, w)
            reference = loss(input, target)
            torch.testing.assert_close(prediction, reference)
            reference.backward()
            prediction.backward()
            torch.testing.assert_close(w.grad, target.grad)
            with torch.no_grad():
                for p in (w, target):
                    p.add_(p.grad, alpha=-.1)
                    p.grad = None
        torch.testing.assert_close(w, target)
        self.assertEqual(self.backend.stats()["compilations"], 2)
        self.assertEqual(self.backend.stats()["executions"], 8)

    def test_regression_objectives(self):
        x = torch.linspace(-3., 3., 15).reshape(3, 5)
        target = torch.rand_like(x)
        self.compare(lambda t: F.mse_loss(t, target, reduction="sum"), x)
        self.compare(lambda t: F.smooth_l1_loss(t, target, beta=.3), x)
        self.compare(lambda t: F.huber_loss(t, target, delta=.8, reduction="none"), x)
        self.compare(lambda t: F.binary_cross_entropy_with_logits(t, target), x)
        self.compare(lambda t: F.logsigmoid(t), x)

    def test_smoothing_and_padding(self):
        labels = torch.tensor([1, 3, -100, 1, -100])
        x = torch.randn(5, 4)
        self.compare(lambda t: F.cross_entropy(t, labels, label_smoothing=.15), x)
        self.compare(lambda t: F.cross_entropy(t, labels, reduction="none"), x)
        weights = torch.tensor([1., 3., 4., .5])
        self.compare(lambda t: F.cross_entropy(t, labels, weight=weights), x)
        labels = torch.full_like(labels, -100)
        self.compare(lambda t: F.cross_entropy(t, labels), x)

    def test_spatial_nll(self):
        x = torch.randn(2, 3, 4, 2)
        target = torch.randint(0, 3, (2, 4, 2))
        self.compare(lambda t: F.cross_entropy(t, target, reduction="sum"), x)

    def test_nll_totals_are_independent(self):
        def totals(scores, target):
            op = torch.ops.aten.nll_loss_forward.default
            a = op(scores, target, None, 0, -100)[1]
            b = op(scores, target, None, 0, -100)[1]
            return a, b, a

        x = torch.randn(2, 3)
        labels = torch.tensor([0, 1])
        graph = make_fx(totals)(x, labels)
        first, second, again = self.backend.lower(graph, [x, labels])(x, labels)
        self.assertIs(first, again)
        first.fill_(7)
        self.assertEqual(second.item(), 0)

    def test_interpolation_endpoints(self):
        x = torch.tensor([1.e20, -1.e20, 9., -3., .25])
        y = torch.tensor([1., .1, 1.e20, -4., .5])
        w = torch.tensor([1., 1., 0., -.8, .5])
        for f, args in ((lambda a, b: torch.lerp(a, b, 1.), (x, y)),
                        (torch.lerp, (x, y, w))):
            with self.subTest(arity=len(args)):
                result = self.backend.lower(make_fx(f)(*args), args)(*args)
                torch.testing.assert_close(result, f(*args))

    def test_smooth_l1_large_beta(self):
        x = torch.tensor([1.e20, -1.e20, 1.e18])
        f = lambda a: F.smooth_l1_loss(a, torch.zeros_like(a), reduction="none", beta=1.e19)
        result = self.backend.lower(make_fx(f)(x), [x])(x)
        torch.testing.assert_close(result, f(x))
        self.assertTrue(result.isfinite().all())

    def test_indexed_embeddings(self):
        ids = torch.tensor([[1, 0], [1, 2], [2, 2]])
        self.compare(lambda w: F.embedding(ids, w, padding_idx=0), torch.randn(3, 5))
        invalid = torch.tensor([7])
        m = make_fx(lambda t, x: F.embedding(t, x))(torch.tensor([1]), torch.randn(3, 5))
        fn = self.backend.lower(m, [torch.tensor([1]), torch.randn(3, 5)])
        with self.assertRaises(ArithmeticFault):
            fn(invalid, torch.randn(3, 5))
        with self.assertRaisesRegex(Unsupported, "exceed signed"):
            fn(torch.tensor([1 << 32]), torch.randn(3, 5))
        self.assertEqual(self.backend.stats()["failed_calls"], 2)

    def test_attention_masked_rectangles(self):
        q = torch.randn(1, 2, 5, 4)
        k = torch.randn(1, 2, 3, 4)
        v = torch.randn_like(k)
        self.compare(lambda a, b, c: F.scaled_dot_product_attention(a, b, c, is_causal=True), q, k, v)
        mask = torch.tensor([[True, False, False], [True, False, True], [False] * 3,
                             [False, False, True], [True, True, True]])
        self.compare(lambda a, b, c: F.scaled_dot_product_attention(a, b, c, mask, scale=.4), q, k, v)

    def test_normalization_and_activations(self):
        x = torch.randn(2, 3, 4)
        self.compare(lambda v: F.layer_norm(v, (3, 4)).sigmoid(), x)
        self.compare(lambda v: F.rms_norm(v, (4,)).log_softmax(-1), x)
        self.compare(lambda v: F.gelu(v, approximate="tanh").softmax(1), x)
        self.compare(lambda v: F.silu(v) * v.tanh(), x)
        self.compare(lambda v: F.leaky_relu(F.hardtanh(v), negative_slope=.25), x)
        self.compare(lambda v: F.softplus(v, beta=1.5), x)
        self.compare(lambda v: v.reciprocal().square(), x.abs() + 1.)

    def test_stacked_and_sliced(self):
        x = torch.randn(2, 7, 5)
        self.compare(lambda v: torch.cat((v.flip([0]), -v), 0)[:, 1::2].sum(0), x)
        self.compare(lambda v: v[:, ::2, 2].square().mean(), x)
        self.compare(lambda v: torch.stack((v, v.sin()), 0).permute(1, 0, 3, 2), x)
        self.compare(lambda v: torch.cat(v.split([3, 1, 3], 1), 1).sigmoid(), x)
        self.compare(lambda v: F.pad(v, (1, 2, 0, 1), value=.75).square(), x)

    def test_output_views_and_duplicate_leaves(self):
        def f(x):
            a = x + 1
            part = a[1:, ::2]
            return (part, a, part, x.t(), None)

        input = torch.randn(4, 5)
        graph = make_fx(f)(input)
        trial = self.backend.lower(graph, [input])
        y, base, other, transposed, empty = trial(input)
        self.assertIs(y, other)
        self.assertIsNone(empty)
        torch.testing.assert_close(y, (input + 1)[1:, ::2])
        base.zero_()
        self.assertFalse(y.any())
        transposed.fill_(2)
        self.assertTrue(input.eq(2).all())
        self.assertEqual(transposed.stride(), input.t().stride())

    def test_pure_view_has_no_kernel(self):
        x = torch.randn(4, 2)
        f = self.backend.lower(make_fx(lambda v: v.t().unsqueeze(0).expand(3, -1, -1))(x), [x])
        out = f(x)
        self.assertEqual(out.stride(), (0, 1, 2))
        self.assertIsNone(self.backend.compilations[0].program.graph)
        self.assertEqual(self.backend.invocations[0].packed_bytes, 0)
        x.zero_()
        self.assertFalse(out.any())

    def test_view_stride_contract(self):
        x = torch.arange(6.).reshape(2, 3)
        other = torch.arange(6.).reshape(3, 2).t()
        f = self.backend.lower(make_fx(lambda a: a.view(-1))(x), [x])
        with self.assertRaisesRegex(Unsupported, "strides"):
            f(other)
        flat = f(x)
        flat[2] = -4
        self.assertEqual(x[0, 2].item(), -4)
        g = self.backend.lower(make_fx(lambda a: a.t().view(-1))(other), [other])
        with self.assertRaisesRegex(Unsupported, "strides"):
            g(x)
        self.assertEqual(g(other).data_ptr(), other.data_ptr())
        h = self.backend.lower(make_fx(lambda a: a.reshape(-1))(other), [other])
        copy = h(other)
        self.assertNotEqual(copy.data_ptr(), other.data_ptr())
        torch.testing.assert_close(copy, other.reshape(-1))

    def test_mixed_storage_and_noncontiguous_tensors(self):
        for kind in (torch.float16, torch.bfloat16, torch.float32, torch.int8, torch.uint8,
                     torch.int32, torch.int64, torch.bool):
            with self.subTest(kind=kind):
                x = torch.arange(8).to(kind).reshape(2, 4).t()
                port = Port.capture("x", x)
                payload = port.pack(x)
                restored = unpack(payload, x.device, x.stride(), kind)
                torch.testing.assert_close(restored, x, check_stride=True)
                restored.zero_()
                self.assertTrue(x.any())
        words = torch.tensor([0, 0x7F81, 0x7FFF, -32768], dtype=torch.int16)
        source = words.view(torch.bfloat16)
        port = Port.capture("bf", source)
        result = unpack(port.pack(source), torch.device("cpu"))
        torch.testing.assert_close(result.view(torch.int16), words)

    def test_native_dtype_rounding(self):
        for kind in (torch.bfloat16, torch.float16):
            with self.subTest(kind=kind):
                x = torch.randn(3, 4, dtype=kind)
                w = torch.randn(4, 6, dtype=kind)
                self.compare(lambda t, a: torch.relu(t @ a), x, w, atol=.025, rtol=.015)

    def test_allocation_lifetime_and_recovery(self):
        x = torch.randn(2, 3)
        with Backend.reference(history=1) as backend:
            f = backend.lower(make_fx(torch.sin)(x), [x])
            with self.assertRaises(Unsupported):
                f(x.t())
            with self.assertRaises(Unsupported):
                f(x.double())
            with self.assertRaises(Unsupported):
                f()
            torch.testing.assert_close(f(x), x.sin())
            torch.testing.assert_close(f(x * 2), (x * 2).sin())
            self.assertEqual(backend.stats()["executions"], 2)
            self.assertEqual(backend.stats()["failed_calls"], 3)
            self.assertEqual(len(backend.invocations), 1)
        with self.assertRaisesRegex(RuntimeError, "closed"):
            f(x)

    def test_explicit_rejection(self):
        x = torch.randn(3, 5)
        for operation in (torch.linalg.inv, torch.sort, torch.empty_like, lambda t: t.add_(2)):
            with self.subTest(fn=operation):
                arg = torch.eye(4) if operation is torch.linalg.inv else x.clone()
                module = make_fx(operation)(arg)
                with self.assertRaises(Unsupported):
                    self.backend.lower(module, [arg])
        self.assertEqual(self.backend.stats()["failed_builds"], 4)
        with self.assertRaises(Unsupported):
            capture(make_fx(torch.sin)(x), [torch.empty(0, 5)])

    def test_limits(self):
        x = torch.randn(4, 5)
        module = make_fx(lambda t: t.sin().exp())(x)
        for name in ("nodes", "payload_bytes", "temporary_bytes"):
            with self.subTest(limit=name), self.assertRaises(Unsupported):
                capture(module, [x], limits=replace(Limits(), **{name: 1}))
        with Backend.reference(reference_limits=ReferenceLimits(max_work=1)) as backend:
            with self.assertRaises(InvalidIR):
                backend.lower(module, [x])
        with self.assertRaises(Unsupported):
            Limits(outputs=False)


class Projection(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.linear = torch.nn.Linear(5, 8)
        self.norm = torch.nn.LayerNorm(8)
        self.register_buffer("floor", torch.tensor([.4]))
        self.register_buffer("delta", torch.tensor([.8]), persistent=False)

    def forward(self, tokens, *, factor=3.):
        r = self.norm(self.linear(tokens["x"]))
        return {"x": (r * self.delta + self.floor) * factor, "y": F.silu(r)}


class ExportTest(unittest.TestCase):
    def test_live_parameters_and_structure(self):
        model = Projection().eval()
        x = torch.randn(2, 3, 5)
        args = ({"x": x},)
        kw = {"factor": 3.}
        ep = torch.export.export(model, args, kw)
        with Backend.reference() as backend:
            execute = backend.exported(ep)
            self.assertEqual(set(execute.parameters), set(model.state_dict()))
            torch.testing.assert_close(execute(*args, **kw), model(*args, **kw))
            with torch.no_grad():
                model.linear.weight.zero_()
            torch.testing.assert_close(execute(*args, **kw), model(*args, **kw))
            other = Projection().eval()
            values = other.state_dict()
            with self.assertRaises(Unsupported):
                execute.rebind({**values, "floor": torch.zeros(4)})
            torch.testing.assert_close(execute(*args, **kw), model(*args, **kw))
            execute.rebind(values)
            torch.testing.assert_close(execute(*args, **kw), other(*args, **kw))
            with self.assertRaises(Unsupported):
                execute(*args, factor=4.)
            with self.assertRaises(Unsupported):
                execute(*args, factor=3)
            with self.assertRaises(Unsupported):
                execute({"y": x}, **kw)
            with self.assertRaises(Unsupported):
                execute.rebind({"floor": values["floor"]})
            self.assertEqual(backend.stats()["executions"], 4)
        with self.assertRaises(RuntimeError):
            execute(*args, **kw)

    def test_reject_dynamic_export(self):
        model = torch.nn.Linear(5, 7)
        x = torch.randn(4, 5)
        rows = torch.export.Dim("rows", min=2, max=8)
        ep = torch.export.export(model, (x,), dynamic_shapes=({0: rows},))
        with Backend.reference() as backend, self.assertRaises(Unsupported):
            backend.exported(ep)

    def test_shape_and_parameter_errors(self):
        model = torch.nn.Linear(5, 4)
        x = torch.randn(4, 5)
        ep = torch.export.export(model, (x,))
        with Backend.reference() as backend:
            call = backend.exported(ep)
            with self.assertRaises(Unsupported):
                call(torch.randn(3, 5))
            with self.assertRaises(Unsupported):
                call(x.double())
            torch.testing.assert_close(call(x), model(x))
            self.assertTrue(all(not t.requires_grad for t in call(x).unbind()))
