# SPDX-License-Identifier: Apache-2.0
"""Packed PyTorch matrices, explicit batch broadcasts and training invariants."""

import torch
import torch.nn.functional as F

from kernel_case import KernelCase, LIBRARY
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.kernels.operators import Operator
from aigpu_torch.precision import FORMATS, Recipe, ScaleBank, encode, set_phase
from aigpu_torch.packed import Projection, Stack, fp8, linear


class Packed(KernelCase):
    def plane(self, shape, fmt, columns=False):
        value = torch.randn(shape)
        result = encode(self.session, value, Recipe(fmt), columns=columns, restore=False)
        return result.columns if columns else result.rows

    def test_all_formats_both_orientations(self):
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                x = self.plane((2, 3, 35), fmt)
                w = self.plane((7, 35), fmt, True)
                y = linear(self.session, x, w)
                self.check_close(y, F.linear(x.dequantize(), w.dequantize()))
                self.assertFalse(y.requires_grad)
                self.assertEqual(y.device.type, "cpu")
                self.assertEqual(self.session.calls()[-1].footprint.inputs, x.nbytes + w.nbytes + 8)

    def test_shared_and_independent(self):
        # Independent weights and a shared activation tensor, including
        # a one-dimensional matrix slice and mixed broadcast directions.
        w = Stack(tuple(self.plane((6, 19), "mxfp4", True) for _ in range(3)))
        self.check_close(w.transpose().dequantize(), w.dequantize().transpose(1, 2), atol=0, rtol=0)
        self.assertEqual(w.nbytes, 3 * w.planes[0].nbytes)
        saved = Stack.from_record(w.as_record())
        for original, fresh in zip(w.planes, saved.planes, strict=True):
            self.assertNotEqual(original.payload.data_ptr(), fresh.payload.data_ptr())
        x = torch.randn(19, requires_grad=True)
        b = torch.randn(3, 6, requires_grad=True)
        self.compare(dict(x=x, bias=b),
                     lambda x, bias: (w.dequantize() @ x) + bias,
                     lambda x, bias: linear(self.session, x, saved, bias, batches=3, shared=("input",)))

    def test_full_batched_mixture(self):
        vals = {
            "input": torch.randn(3, 2, 5), "weight": torch.randn(4, 5),
            "down": torch.randn(3, 2, 5), "up": torch.randn(4, 2),
            "residual": torch.randn(3, 2, 4), "gate": torch.randn(2, 4),
            "bias": torch.randn(4), "gain": torch.randn(3, 4),
            "row_bias": torch.randn(2), "row_gain": torch.randn(3, 2),
        }
        frozen = ("weight", "up", "gate", "bias", "row_bias")
        for value in vals.values():
            value.requires_grad_()
        recipes = {key: Recipe(mode="fixed", initial=1.) for key in
                   ("input", "down", "up", "residual", "weight", "gate")}
        bank = ScaleBank(self.session, recipes)

        def target(**args):
            def ste(value):
                reconstructed = value.detach().to(torch.float8_e4m3fn).float()
                return (value - value.detach()) + reconstructed

            data = {key: ste(v) if key in recipes else v for key, v in args.items()}
            product = data["input"] @ data["weight"].T
            product = product + .3 * (data["input"] @ data["down"].transpose(1, 2)) @ data["up"].T
            rows = (product * data["row_gain"][..., None] + data["row_bias"][:, None])
            projected = rows * data["gain"][:, None, :] + data["bias"] + data["residual"]
            return F.silu(projected) * data["gate"]

        def actual(**args):
            return linear(self.session, **args, bank=bank, batches=3, shared=frozen,
                          columns=("down", "weight"), adapter=.3, activation="silu")

        self.compare(vals, target, actual, atol=6e-5)
        for key, h in bank.histories().items():
            self.assertEqual(h.steps, 1 if key in frozen else 3)

    def test_estimate_and_no_cast_before_admission(self):
        x = torch.randn(2, 15, requires_grad=True)
        w = torch.randn(4, 15, requires_grad=True)
        bank = ScaleBank(self.session, fp8())
        p = Projection(Operator("linear", arithmetic="fp64"), columns=("weight",))
        need = p.estimate(self.session, x, w, bank=bank)
        self.assertEqual(need.saved_bytes, x.numel() + w.numel())
        self.assertEqual(need.forward.inputs, need.saved_bytes + 8)
        self.assertGreater(need.backward.staging, need.forward.staging)
        self.assertFalse(p.estimate(self.session, x, w, bank=bank, gradients=()).backward)
        self.assertFalse(self.session.stats()["attempted"])
        with Session(LIBRARY, budget=Budget(staging_bytes=need.backward.staging - 1)) as tiny:
            private = ScaleBank(tiny, fp8())
            with self.assertRaises(ResourceError):
                p(tiny, x, w, bank=private)
            self.assertFalse(tiny.stats()["attempted"])
        p(self.session, x, w, bank=bank).sum().backward()
        calls = [c for c in self.session.calls() if c.name == "packed.linear"]
        self.assertEqual([c.footprint for c in calls], [need.forward, need.backward])

    def test_malformed_prepacked_and_mutation(self):
        weight = self.plane((3, 17), "mxe2m3")
        x = torch.randn(2, 17, requires_grad=True)
        bank = ScaleBank(self.session, {"input": Recipe()})
        result = linear(self.session, x, weight, bank=bank)
        weight.payload[0, -1] = 1
        with self.assertRaisesRegex(RuntimeError, "modified"):
            result.sum().backward()
        last = bank.histories()
        with self.assertRaises(KernelError):
            linear(self.session, x, weight, bank=bank)
        self.assertEqual(last, bank.histories())
        self.assertEqual(self.session.calls()[-1].name, "packed.linear")
        self.assertFalse(self.session.calls()[-1].success)
        weight.payload.resize_(1)
        with self.assertRaises(ValueError):
            linear(self.session, x, weight)
        self.assertIsNone(x.grad)

    def test_failed_forward_and_backward_rollback(self):
        x = torch.ones(2, 5, requires_grad=True)
        w = torch.ones(3, 5, requires_grad=True)
        bank = ScaleBank(self.session, fp8())
        with torch.no_grad():
            w[0, 0] = torch.inf
        with self.assertRaises(KernelError):
            linear(self.session, x, w, bank=bank)
        self.assertFalse(bank.reports())
        with torch.no_grad():
            w.fill_(1.)
        out = linear(self.session, x, w, bank=bank)
        saved = bank.histories()
        with self.assertRaises(KernelError):
            out.backward(torch.full_like(out, torch.inf))
        self.assertEqual(saved, bank.histories())
        self.assertIsNone(w.grad)
        self.assertIsNone(x.grad)
        out.backward(torch.ones_like(out))
        self.assertEqual(bank.histories()["upstream"].steps, 1)

    def test_retained_graph_and_step_changes(self):
        x = torch.randn(2, 7, requires_grad=True)
        w = torch.randn(3, 7, requires_grad=True)
        bank = ScaleBank(self.session, {"input": Recipe(), "weight": Recipe()})
        a = linear(self.session, x, w, bank=bank)
        adjoint = torch.randn_like(a)
        ga = torch.autograd.grad(a, [x, w], adjoint, retain_graph=True)
        linear(self.session, x * 20., w * .25, bank=bank)
        gb = torch.autograd.grad(a, [x, w], adjoint)
        for first, second in zip(ga, gb, strict=True):
            self.check_close(first, second, rtol=0, atol=0)
        self.assertEqual(bank.histories()["input"].steps, 2)
        out = linear(self.session, x, w, bank=bank)
        set_phase(bank, "calibrate")
        with self.assertRaisesRegex(RuntimeError, "configuration changed"):
            out.sum().backward()

    def test_operand_contracts(self):
        x = torch.randn(3, 2, 8)
        w = self.plane((4, 8), "int8")
        for opts in (dict(columns=("weight",)), dict(peers={"input": (4.,)}),
                     dict(batches=3), dict(batches=2, shared=("weight",)),
                     dict(batches=3, shared=("bias",)), dict(shared=("input",)),
                     dict(beta=1.), dict(adapter=.125), dict(down=torch.ones(2, 8)),
                     dict(bank=ScaleBank(self.session, {"weight": Recipe()})),
                     dict(gain=self.plane((4,), "int4")), dict(bias=torch.ones(3))):
            with self.assertRaises(ValueError):
                linear(self.session, x, w, **opts)
        with self.assertRaises(ValueError):
            Stack((w, w.transpose()))
        with self.assertRaises(ValueError):
            Projection().estimate(self.session, x, w, gradients=("weight",))

    def test_narrowing_is_atomic(self):
        a = torch.full((2, 5), 300., dtype=torch.float16)
        b = torch.full((3, 5), 300., dtype=torch.float16)
        bank = ScaleBank(self.session, fp8())
        with self.assertRaises(FloatingPointError):
            linear(self.session, a, b, bank=bank)
        self.assertFalse(bank.reports())
