# SPDX-License-Identifier: Apache-2.0
"""Ragged normalization, mixed reset groups and trainable feature compression."""

from itertools import product

import torch

from aigpu_torch.audio.energy import EnergyNorm, Segments, rate_from_time_constant, time_constant
from aigpu_torch.audio.features import FeatureBatch
from aigpu_torch.audio.pcen import PARAMETERS, PCEN, replay_stride
from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.speech.text import FrameClock
from kernel_case import KernelCase, LIBRARY
from pcen_roundtrip import example, oracle, run


class Norm(KernelCase):
    def test_live_client(self):
        run(self.session)

    def test_optimum(self):
        for n in range(1, 501):
            def size(k):
                return (n + k - 1) // k + (k if k > 1 else 0)
            self.assertEqual(size(replay_stride(n)), min(size(k) for k in range(1, n + 1)))

    def test_time_constants(self):
        for hop in (1, 43, 512):
            for seconds in (.25, 2., 1.e5):
                rate = rate_from_time_constant(seconds, 16000, hop)
                value = time_constant(rate, 16000, hop)
                self.assertAlmostEqual(value / seconds, 1., places=6)
        self.assertEqual(time_constant(1., 16000, 5), 0.)
        with self.assertRaises(ValueError):
            time_constant(0., 16000, 1)
        with self.assertRaises(ValueError):
            rate_from_time_constant(-.1, 16000, 1)

    def test_selective_gradients(self):
        for name in ("input", "initial", "reference", *PARAMETERS):
            args = {k: v.detach().requires_grad_(k == name) for k, v in example().items()}
            spec = PCEN(radius=1)
            result = spec(self.session, **args)
            expected = oracle(spec, **args)
            loss = result.result.sum() + result.final_state.sum()
            loss.backward()
            ref, = torch.autograd.grad(expected.result.sum() + expected.final_state.sum(), args[name])
            self.check_close(args[name].grad, ref)
            self.assertEqual(self.session.calls()[-1].gradients, (name,))
            self.assertIsNone(result.trace)

    def test_max_tie(self):
        args = example(1, 2, 4)
        args["reference"] = torch.ones(1, 2, 4, requires_grad=True)
        spec = PCEN(radius=2**32 - 1, prime=True)
        del args["initial"]
        a = spec(self.session, **args)
        b = oracle(spec, **args)
        actual, = torch.autograd.grad(a.result.sum(), args["reference"])
        desired, = torch.autograd.grad(b.result.sum(), args["reference"])
        self.check_close(actual, desired)
        self.assertEqual(actual[..., 1:].count_nonzero(), 0)

    def test_exponent_tiny_offset(self):
        x = torch.ones(1, 1, 1)
        exponent = torch.tensor(1., requires_grad=True)
        result = PCEN()(self.session, x, smoothing=torch.tensor(1.), strength=torch.tensor(0.),
                        bias=torch.tensor(2.**-80), epsilon=torch.tensor(1.), exponent=exponent)
        result.result.backward(x * (2.**80))
        self.assertAlmostEqual(exponent.grad.item(), 56.45177444, places=5)

    def test_final_only_and_empty(self):
        args = example(2, 6, 3)
        args.pop("reference")
        kwargs = dict(lengths=torch.tensor([0, 5]), trace=True)
        a = PCEN()(self.session, **args, **kwargs)
        b = oracle(PCEN(), **args, **kwargs)
        variables = (args["input"], args["initial"])
        actual = torch.autograd.grad(a.final_state.sum(), variables)
        expected = torch.autograd.grad(b.final_state.sum(), variables)
        for lhs, rhs in zip(actual, expected):
            self.check_close(lhs, rhs)
        self.check_close(a.final_state, b.final_state)
        self.check_close(a.final_state[0], args["initial"][0])
        self.check_close(actual[1][0], torch.ones(3))
        self.assertEqual(a.result[0].count_nonzero(), 0)
        self.assertEqual(a.trace[0].count_nonzero(), 0)
        self.assertEqual(actual[0][0].count_nonzero(), 0)

    def test_segments(self):
        for prime, use_ref, width in product((False, True), (False, True), (1, 3, 9)):
            spec = PCEN(radius=1, stride=4, prime=prime)
            args = example(4, 7, 3)
            if prime:
                args.pop("initial")
            if not use_ref:
                args.pop("reference")
            reset = torch.zeros(4, 7, dtype=torch.bool)
            reset[0, 1] = reset[1, 4] = reset[2, 5] = True
            reset[:, 6] = True
            settings = dict(lengths=torch.tensor([7, 6, 5, 0]), reset=reset, trace=True)
            expected = oracle(spec, **args, **settings)
            native = spec(self.session, **args, **settings)
            actual = Segments(width)(self.session, spec, **args, **settings)
            seeds = tuple(torch.randn_like(x) for x in actual[:2])
            grads = torch.autograd.grad(expected[:2], tuple(args.values()), seeds)
            for value in (native, actual):
                for a, b in zip(value, expected):
                    self.check_close(a, b)
                observed = torch.autograd.grad(value[:2], tuple(args.values()), seeds)
                for a, b in zip(observed, grads):
                    self.check_close(a, b)

    def test_detached_segments(self):
        args = example(2, 6, 4)
        out = Segments(3, truncate=True)(self.session, PCEN(), **args)
        out.final_state.sum().backward()
        self.assertEqual(args["reference"].grad[:, :3].count_nonzero(), 0)
        self.assertGreater(args["reference"].grad[:, 3:].count_nonzero(), 0)

    def test_admission(self):
        args = example(2, 7, 4)
        spec = PCEN()
        n = spec.estimate(self.session, **args)
        with Session(LIBRARY, budget=Budget(staging_bytes=n.staging - 1)) as session:
            with self.assertRaises(ResourceError):
                spec.estimate(session, **args)
            self.assertFalse(session.calls())
        with self.assertRaises(ValueError):
            Segments(1, limit=6)(self.session, spec, **args)
        with self.assertRaises(ValueError):
            Segments(7, limit=1)(self.session, spec, **args, reset=torch.ones(2, 7, dtype=torch.bool))
        with self.assertRaises(ValueError):
            Segments(7, max_reset_elements=10)(self.session, spec, **args, reset=torch.zeros(2, 7))
        with self.assertRaises(ValueError):
            Segments(7)(self.session, spec, **args, reset=torch.full((2, 7), 2))
        self.assertFalse(self.session.calls())

    def test_invalid_controls(self):
        args = example()
        for spec in (PCEN(prime=True), PCEN(stride=4)):
            with self.assertRaises(ValueError):
                spec(self.session, **args)
        for kw in (dict(smoothing=torch.ones(1)), dict(initial=torch.randn(2, 2)),
                   dict(reference=torch.ones(3, 2, 3)), dict(lengths=torch.ones(2))):
            with self.assertRaises(ValueError):
                PCEN()(self.session, **(args | kw))
        for kw in (dict(smoothing=torch.tensor(-.25)), dict(strength=torch.tensor(1.01)),
                   dict(exponent=torch.tensor(0.)), dict(bias=torch.tensor(0.)), dict(input=-args["input"])):
            with self.assertRaises(KernelError):
                PCEN()(self.session, **(args | kw))

    def test_deferred_controls(self):
        from unittest.mock import patch
        args = example()
        args["reset"] = torch.zeros(1, dtype=torch.bool).expand(2, 3)
        args["lengths"] = torch.tensor(2).expand(2)
        with Session(LIBRARY, budget=Budget(staging_bytes=1)) as session:
            with patch.object(torch.Tensor, "to", side_effect=AssertionError("premature cast")):
                with self.assertRaises(ResourceError):
                    PCEN().estimate(session, **args)
        with self.assertRaises(ValueError):
            EnergyNorm(self.session, 3, trainable=("smoothing",), smoothing=2.**-140)

    def test_layer(self):
        norm = EnergyNorm(self.session, 3, spec=PCEN(1, prime=True), trainable=PARAMETERS, shared=("epsilon",),
                          segments=Segments(2), device=self.device)
        self.assertIn("channels=3", repr(norm))
        self.assertEqual(dict(norm.named_parameters())["raw_epsilon"].ndim, 0)
        self.assertEqual(dict(norm.named_parameters())["raw_bias"].numel(), 3)
        f = FeatureBatch(torch.rand(2, 5, 3, device=self.device, requires_grad=True),
                         torch.tensor([5, 3]), FrameClock(16000, 160))
        z, state = norm.features(f, reference=f)
        self.assertEqual(z.clock, f.clock)
        self.assertTrue(torch.equal(z.lengths, f.lengths))
        (z.data.sum() + state.sum()).backward()
        for value in (f.data, *norm.parameters()):
            self.assertTrue(torch.isfinite(value.grad).all().item())
        self.assertEqual(f.data.grad.cpu()[1, 3:].count_nonzero(), 0)

    def test_controls(self):
        for params in (dict(strength=0., trainable=("strength",)), dict(shared=("unknown",)),
                       dict(bias=0.), dict(epsilon=-1.), dict(smoothing=0.)):
            with self.assertRaises(ValueError):
                EnergyNorm(self.session, 3, **params)
        module = EnergyNorm(self.session, 3, bias=500., trainable=("bias", "smoothing"))
        self.assertEqual(module.controls()["bias"].item(), 500.)
        self.assertAlmostEqual(module.controls()["smoothing"].item(), .025)
        self.assertIn("fixed_exponent", module.state_dict())

    def test_mutation(self):
        args = example()
        out = PCEN()(self.session, **args)
        with torch.no_grad():
            args["strength"].fill_(.5)
        with self.assertRaises(RuntimeError):
            out.result.sum().backward()
        self.assertEqual(self.session.stats()["completed"], 1)
