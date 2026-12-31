# SPDX-License-Identifier: Apache-2.0
import copy
from concurrent.futures import ThreadPoolExecutor
import json
import pickle
from unittest import mock

import torch
import torch.nn.functional as F

from kernel_case import LIBRARY, KernelCase
from aigpu_torch.kernels import (
    Activation, Budget, Footprint, KernelError, Operator, ResourceError, Session,
    linear, normalize, pointwise, softmax,
)
from operator_roundtrip import exercise


class Ownership(KernelCase):
    def test_session_history(self):
        with Session(LIBRARY, budget=Budget(history=2)) as session:
            self.assertEqual(session.backend, "host")
            self.assertFalse(session.closed)
            self.assertTrue(session.library.is_file())
            self.assertIsNone(session.module)
            for _ in range(5):
                pointwise(session, torch.ones(1), "relu")
            self.assertEqual(session.stats()["completed"], 5)
            self.assertEqual([x.sequence for x in session.calls()], [3, 4])
            self.assertGreater(session.stats()["peak_staging"], 0)
            json.dumps([c.as_record() for c in session.calls()])
            for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.assertRaises(TypeError):
                    operation(session)
        self.assertTrue(session.closed)
        session.close()
        with self.assertRaisesRegex(RuntimeError, "closed"):
            with session:
                pass

    def test_budget_before_execution(self):
        for kwargs in ({"history": -1}, {"staging_bytes": True}, {"workers": 65537},
                       {"device_bytes": 0}, {"workers": 0}):
            with self.assertRaises(ValueError):
                Budget(**kwargs)
        x = torch.ones(4, requires_grad=True)
        with Session(LIBRARY, budget=Budget(staging_bytes=7)) as limited:
            with self.assertRaises(ResourceError):
                pointwise(limited, x, "silu")
            self.assertEqual(limited.stats()["attempted"], 0)
        with self.assertRaises(ResourceError):
            Footprint(1, 1, 1, 2).admit(Budget(device_bytes=1))
        with self.assertRaises(ValueError):
            Footprint(1, 1, -1, 0)
        op = Operator("pointwise", "silu")
        forward = op.estimate(self.session, x, gradients=())
        backward = op.estimate(self.session, x)
        self.assertGreater(backward.staging, forward.staging)
        with Session(LIBRARY, budget=Budget(staging_bytes=forward.staging)) as limited:
            out = op(limited, x)
            with self.assertRaises(ResourceError):
                out.sum().backward()
            self.assertEqual(limited.stats()["completed"], 1)
            self.assertIsNone(x.grad)

    def test_cross_thread_pullback(self):
        def run(i):
            x = torch.full((2, 3), i / 10., device=self.device, requires_grad=True)
            y = pointwise(self.session, x, "tanh")
            y.sum().backward()
            self.check_close(x.grad.cpu(), 1 - y.detach().cpu().square())

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(run, range(12)))
        self.assertEqual(self.session.stats()["pullbacks"], 12)
        self.assertEqual([c.sequence for c in self.session.calls()], list(range(24)))

    def test_process_guard_and_closed_pullback(self):
        x = torch.randn(5, requires_grad=True)
        loss = pointwise(self.session, x, "relu").sum()
        with mock.patch("aigpu_torch.kernels.session.os.getpid", return_value=-1):
            with self.assertRaisesRegex(RuntimeError, "fork"):
                self.session.stats()
        self.session.close()
        with self.assertRaisesRegex(RuntimeError, "closed"):
            loss.backward()
        self.assertIsNone(x.grad)

    def test_versions_and_retain_graph(self):
        x = torch.randn(3, 4, requires_grad=True)
        w = torch.randn(5, 4)
        y = linear(self.session, x, w).sum()
        g, = torch.autograd.grad(y, x, retain_graph=True)
        self.check_close(g, w.sum(0).expand(3, 4))
        w.add_(2)
        with self.assertRaisesRegex(RuntimeError, "modified by an inplace operation"):
            y.backward()
        self.assertEqual(self.session.stats()["attempted"], 2)

    def test_invalid_tensor_and_error_recovery(self):
        for bad in (torch.empty(0), torch.ones(4, dtype=torch.float64), torch.zeros(3, device="meta"),
                    torch.ones(1, dtype=torch.int8), torch.ones(2).to_sparse(), 1, torch.tensor(1.)):
            with self.assertRaises(ValueError):
                pointwise(self.session, bad, "elu")
        x = torch.ones(2, 4)
        with self.assertRaises(ValueError):
            linear(self.session, x, torch.randn(3, 4, device="aigpu"))
        with self.assertRaises(ValueError):
            linear(self.session, x, torch.randn(3, 4), torch.randn(1))
        with self.assertRaises(KernelError) as caught:
            pointwise(self.session, x * torch.nan, "silu")
        self.assertEqual(caught.exception.operation, "aigpu_op")
        self.assertGreater(caught.exception.status, 0)
        self.assertFalse(self.session.calls()[-1].success)
        self.check_close(pointwise(self.session, x, "identity"), x)
        self.assertEqual(self.session.stats()["failed"], 1)


class Operators(KernelCase):
    def test_roundtrip(self):
        result = exercise(self.session, device=self.device)
        self.assertEqual(result["run"]["pullbacks"], 4)
        self.assertLess(max(result["derivative_errors"]), 1e-5)

    def test_activations(self):
        for spec, expected in (
            ("identity", lambda x: x), ("relu", F.relu), (Activation.clamp(-.8, 1.), lambda x: x.clamp(-.8, 1.)),
            (Activation.leaky_relu(), F.leaky_relu), (Activation.elu(), F.elu),
            ("sigmoid", torch.sigmoid), ("tanh", torch.tanh), ("softplus", F.softplus),
            ("silu", F.silu), ("gelu", F.gelu), ("gelu_tanh", lambda x: F.gelu(x, approximate="tanh")),
            ("hard_swish", F.hardswish), ("mish", F.mish), ("squared_relu", lambda x: F.relu(x).square()),
        ):
            with self.subTest(activation=spec):
                self.compare({"x": torch.randn(3, 5).T.requires_grad_()}, lambda x: expected(x),
                             lambda x: pointwise(self.session, x, spec))

    def test_full_projection_and_strides(self):
        values = {k: torch.randn(*shape, requires_grad=True) for k, shape in (
            ("x", (2, 3, 4)), ("weight", (5, 4)), ("gain", (5,)), ("bias", (5,)), ("gate", (2, 3, 5)),
            ("down", (2, 4)), ("up", (5, 2)), ("row_gain", (2, 3)), ("row_bias", (2, 3)),
            ("residual", (2, 3, 5)),
        )}
        values["weight"] = torch.randn(4, 5).T.requires_grad_()

        def reference(x, weight, gain, bias, gate, down, up, row_gain, row_bias, residual):
            p = F.linear(x, weight) - .15 * F.linear(F.linear(x, down), up)
            row = .5 * p * row_gain.unsqueeze(-1) + row_bias.unsqueeze(-1)
            return torch.tanh(row * gain + bias - .3 * residual) * gate

        for mode in ("fma", "compensated", "fp64"):
            self.compare(values, reference,
                         lambda **v: linear(self.session, **v, adapter=-.15, activation="tanh",
                                            alpha=.5, beta=-.3, arithmetic=mode))

    def test_grouped_norm(self):
        for rms in (True, False):
            def reference(x, residual, gain, bias, gate):
                parts = (.5 * x + residual).split((3, 2, 2), -1)
                rows = [p if rms else p - p.mean(-1, keepdim=True) for p in parts]
                norm = torch.cat([v * torch.rsqrt(v.square().mean(-1, keepdim=True) + .1)
                                  for v in rows], dim=-1)
                return (norm * (1 + gain) + bias) * gate

            values = {k: torch.randn(*s, requires_grad=True) for k, s in (
                ("x", (4, 7)), ("residual", (4, 7)), ("gain", (7,)), ("bias", (7,)), ("gate", (4, 7)),
            )}
            self.compare(values, reference,
                         lambda **v: normalize(self.session, **v, rms=rms, unit_offset=True,
                                               epsilon=.1, groups=3, alpha=.5))

    def test_scores_and_alias(self):
        x = torch.randn(2, 4, requires_grad=True)
        self.compare({"x": x, "bias": torch.randn(4, requires_grad=True)},
                     lambda x, bias: (2 * torch.tanh((1.5 * x + bias) / 2)).softmax(-1),
                     lambda x, bias: softmax(self.session, x, scale=.5, cap=2, bias=bias, score_bias=x))
        view = x[0].expand(6, -1)
        pointwise(self.session, view, "identity").sum().backward()
        self.check_close(x.grad, torch.tensor([[6.] * 4, [0.] * 4]))

    def test_lower_precision_casts(self):
        for dtype in (torch.float16, torch.bfloat16):
            x = torch.randn(7).to(self.device, dtype).requires_grad_()
            w = torch.randn(4, 7, device=self.device, requires_grad=True)
            y = linear(self.session, x, w)
            self.assertEqual(y.dtype, dtype)
            self.check_close(y, F.linear(x.cpu().float(), w.cpu()).to(dtype))
            y.sum().backward()
            self.assertEqual(x.grad.dtype, dtype)
            self.assertEqual(w.grad.dtype, torch.float32)

    def test_invalid_options(self):
        x = torch.ones(2, 4)
        for fn in (lambda: Activation.clamp(1, -1), lambda: Activation("gelu", first=2.),
                   lambda: Activation.leaky_relu(-1), lambda: Operator("linear", adapter=1)(self.session, x),
                   lambda: Operator("linear").estimate(self.session, x, weight=x, gradients=("bias",)),
                   lambda: Operator("softmax").estimate(self.session, x, gradients=("input", "input")),
                   lambda: pointwise(self.session, x, "bad"), lambda: normalize(self.session, x, groups=5),
                   lambda: normalize(self.session, x, epsilon=1e-78), lambda: softmax(self.session, x, scale=0),
                   lambda: linear(self.session, x, x, arithmetic="unknown"),
                   lambda: softmax(self.session, x, cap=True),
                   lambda: normalize(self.session, x, unit_offset=True)):
            with self.assertRaises((ValueError, TypeError)):
                fn()
        self.assertEqual(self.session.stats()["attempted"], 0)
