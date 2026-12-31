# SPDX-License-Identifier: Apache-2.0
"""Check lattice costs, ties, path interpretation and pullbacks."""

from itertools import product

import torch

from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.retrieval.alignment import TimeWarp
from alignment_roundtrip import example, oracle, run
from kernel_case import KernelCase, LIBRARY


class AlignmentTests(KernelCase):
    def test_live_client(self):
        run(self.session)

    def test_enumerated(self):
        for cost, reduction, hard, normalize in product(("absolute", "squared"), ("none", "sum", "mean"),
                                                        (False, True), (True, False)):
            spec = TimeWarp(cost, reduction, normalize=normalize)
            args = example()
            if hard:
                args["gamma"] = torch.tensor(0.)
            lengths = dict(left_lengths=torch.tensor([3, 2]), right_lengths=torch.tensor([4, 1]))
            actual = spec(self.session, **args, **lengths, report=True)
            expected, report = oracle(spec, **args, **lengths)
            self.check_close(actual.loss, expected)
            self.check_close(actual.visits, report)
            seed = torch.randn_like(expected)
            variables = tuple(v for v in args.values() if v.requires_grad)
            a = torch.autograd.grad(actual.loss, variables, seed)
            b = torch.autograd.grad(expected, variables, seed)
            for lhs, rhs in zip(a, b):
                self.check_close(lhs, rhs)
            if hard:
                self.assertEqual(actual.paths()[0][-1], (2, 3))
            else:
                with self.assertRaises(ValueError):
                    actual.paths()

    def test_diagonal_tie(self):
        x = torch.ones(2, 3, 4, requires_grad=True)
        y = x.detach().clone()
        result = TimeWarp().hard(self.session, x, y, report=True)
        self.assertEqual(result.paths(), (((0, 0), (1, 1), (2, 2)),) * 2)
        self.assertEqual(result.centers().tolist(), [[0., 1., 2.]] * 2)
        self.assertEqual(result.path_length.tolist(), [3., 3.])
        result.loss.backward()
        self.assertFalse(x.grad.any())

    def test_transfer(self):
        x = torch.ones(1, 3, 2, device=self.device)
        y = torch.ones(1, 4, 2, device=self.device)
        z = TimeWarp().hard(self.session, x, y, left_lengths=torch.tensor([2]), right_lengths=torch.tensor([3]),
                            report=True)
        self.assertEqual(z.paths(), (((0, 0), (0, 1), (1, 2)),))
        self.assertEqual(z.centers().cpu().tolist(), [[.5, 2., -1.]])
        self.assertEqual(z.centers(reverse=True).cpu().tolist(), [[0., 0., 1., -1.]])
        features = torch.tensor([[[1.], [3.], [7.], [float("nan")]]], device=self.device, requires_grad=True)
        out = z.transfer(features)
        self.assertEqual(out.cpu().tolist(), [[[2.], [7.], [0.]]])
        out.sum().backward()
        self.assertEqual(features.grad.cpu().tolist(), [[[.5], [.5], [1.], [0.]]])

    def test_infeasible(self):
        args = example()
        mask = torch.ones(2, 3, 4, dtype=torch.bool)
        mask[1, 0, 0] = False
        with self.assertRaises(KernelError):
            TimeWarp()(self.session, **args, mask=mask)
        y = TimeWarp(reduction="none", zero_infinity=True)(self.session, **args, mask=mask, report=True)
        self.assertEqual(y.feasible.tolist(), [True, False])
        self.assertEqual(y.loss[1].item(), 0.)
        y.loss.sum().backward()
        self.assertFalse(args["right"].grad[1].any())
        with self.assertRaises(KernelError):
            TimeWarp(radius=0)(self.session, **args)

    def test_empty_inputs(self):
        x, y = torch.rand(2, 3, 4), torch.rand(2, 5, 4)
        p = TimeWarp(reduction="none", zero_infinity=True)
        out = p.hard(self.session, x, y, left_lengths=torch.tensor([0, 1]),
                     right_lengths=torch.tensor([0, 0]), report=True)
        self.assertEqual(out.paths(), ((), ()))
        self.assertFalse(out.loss.any())
        self.assertFalse(out.feasible.any())

    def test_divergence(self):
        args = example()
        args.pop("gaps")
        spec = TimeWarp(reduction="none")
        x, y = args.pop("left"), args.pop("right")
        actual = spec.divergence(self.session, x, y, **args)
        expected = oracle(spec, x, y, **args)[0].double()
        for data in (x, y):
            expected -= .5 * oracle(spec, data, data, **args)[0].double()
        self.check_close(actual, expected.float())
        operands = (x, y, *args.values())
        a = torch.autograd.grad(actual.sum(), operands)
        b = torch.autograd.grad(expected.sum(), operands)
        for left, right in zip(a, b):
            self.check_close(left, right)
        self.assertEqual(spec.divergence(self.session, x, x, **args).abs().max().item(), 0.)

    def test_preflight(self):
        x, y = torch.rand(1, 1, 2), torch.rand(1, 20, 2)
        g = torch.tensor(.4, requires_grad=True)
        spec = TimeWarp()
        cap = spec.estimate(self.session, x, y, g).staging
        with Session(LIBRARY, budget=Budget(staging_bytes=cap)) as session:
            with self.assertRaises(ResourceError):
                spec.divergence(session, x, y, g)
            self.assertFalse(session.calls())
        with self.assertRaises(ValueError):
            TimeWarp(max_cells=40).divergence(self.session, x, y, g)
        self.assertFalse(self.session.calls())

    def test_gradient_subsets(self):
        for name in example():
            args = {k: v.detach().requires_grad_(k == name) for k, v in example().items()}
            spec = TimeWarp("absolute", "sum")
            loss = spec(self.session, **args)
            loss.backward()
            result = oracle(spec, **args)[0]
            ref, = torch.autograd.grad(result, args[name])
            self.check_close(args[name].grad, ref)
            self.assertEqual(self.session.calls()[-1].gradients, (name,))

    def test_invalid_parameters(self):
        args = example()
        spec = TimeWarp()
        for kwargs in (dict(gaps=torch.ones(3)), dict(left_lengths=torch.tensor([2, 3])),
                       dict(mask=torch.ones(2, 3, 4)), dict(right=torch.rand(2, 3, 7))):
            with self.assertRaises(ValueError):
                spec(self.session, **(args | kwargs))
        for kwargs in (dict(gamma=torch.tensor(-.2)), dict(mask=torch.full((2, 3, 4), 2)),
                       dict(gaps=torch.tensor([.1, -.1]))):
            with self.assertRaises(KernelError):
                spec(self.session, **(args | kwargs))

    def test_version_checks(self):
        args = example()
        loss = TimeWarp()(self.session, **args)
        with torch.no_grad():
            args["gamma"].add_(.1)
        with self.assertRaises(RuntimeError):
            loss.backward()
        self.assertEqual(self.session.stats()["completed"], 1)
