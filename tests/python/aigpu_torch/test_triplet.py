# SPDX-License-Identifier: Apache-2.0
"""Native mining against exhaustive selection and PyTorch autograd."""

from itertools import product

import torch

from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.retrieval import DROP, NEGATIVE
from aigpu_torch.retrieval.triplet import Triplet, TripletLoss
from kernel_case import KernelCase, LIBRARY
from triplet_roundtrip import example, oracle, run


class Ranking(KernelCase):
    def test_live_client(self):
        run(self.session)

    def test_mining(self):
        for distance, mining, swap in product(("squared", "manhattan", "euclidean"),
                                               ("hard", "semi", "semi_only", "explicit"), (True, False)):
            spec = Triplet(mining, distance, swap=swap, epsilon=.05, temperature=.25)
            args = example()
            if mining == "explicit":
                controls = dict(tuples=torch.tensor([[0, 1, 2], [1, 2, 3], [1, 2, 4], [2, 5, 0], [0, 5, 2],
                                                     [DROP, DROP, DROP]]))
            else:
                controls = dict(labels=torch.tensor([1, 2, 1, 2, 1, NEGATIVE]), groups=torch.tensor([0, 0, 1, 1, 1, 3]))
            out = spec(self.session, **args, **controls, report=True)
            loss, report = oracle(spec, **args, **controls)
            self.check_close(out.loss, loss)
            self.check_close(out.report, report)
            self.assertFalse(out.report.requires_grad)
            a = torch.autograd.grad(out.loss, tuple(args.values()))
            b = torch.autograd.grad(loss, tuple(args.values()), allow_unused=True)
            for actual, ref in zip(a, b):
                self.check_close(actual, ref if ref is not None else torch.zeros_like(actual))
            replay = spec.explicit()(self.session, **args, tuples=out.tuples(), report=True)
            self.check_close(replay.report, out.report, atol=0., rtol=0.)
            self.check_close(replay.loss, out.loss, atol=0., rtol=0.)

    def test_euclidean_boundary(self):
        x = torch.tensor([[0.], [1.], [2.]], requires_grad=True)
        margin = torch.tensor(1., requires_grad=True)
        objective = Triplet("explicit", "euclidean")
        result = objective(self.session, x, margin, tuples=torch.tensor([[0, 1, 2]]), report=True)
        self.assertFalse(result.active.any())
        result.loss.backward()
        self.assertEqual(margin.grad.item(), 0.)
        self.assertEqual(x.grad.count_nonzero(), 0)

    def test_disabled_and_ties(self):
        x = torch.ones(6, 2)
        controls = dict(labels=torch.tensor([0, 0, 0, 1, DROP, NEGATIVE]))
        margin = torch.tensor(.25)
        out = Triplet()(self.session, x, margin, report=True, **controls)
        self.assertEqual(out.indices[0].tolist(), [0, 1, 3])
        self.assertEqual(out.indices[1].tolist(), [1, 0, 3])
        self.assertEqual(out.summary()["selected"], 3)
        self.assertEqual(out.tuples(compact=True).shape, (3, 3))
        self.assertEqual(out.swapped.count_nonzero(), 0)
        self.assertEqual(out.distances.count_nonzero(), 0)
        self.assertEqual(out.unweighted.sum().item(), .75)
        with self.assertRaises(KernelError):
            Triplet(strict=True)(self.session, x, margin, **controls)
        result = Triplet("semi_only")(self.session, x, margin, report=True, **controls)
        self.assertFalse(result.valid.any())
        self.assertEqual(result.summary()["active"], 0)

    def test_reductions(self):
        values = torch.tensor([[0.], [1.], [2.], [5.]], requires_grad=True)
        triples = torch.tensor([[0, 1, 3], [0, 3, 1], [1, 0, 2]])
        margin = torch.tensor(.5, requires_grad=True)
        for reduction, factor in (("mean", 3), ("sum", 1), ("active_mean", 2)):
            spec = Triplet("explicit", reduction=reduction)
            out = spec(self.session, values, margin, tuples=triples)
            self.assertAlmostEqual(out.item(), 25. / factor, places=5)
            gradient, = torch.autograd.grad(out, margin)
            self.assertAlmostEqual(gradient.item(), 2. / factor)

    def test_aligned(self):
        module = TripletLoss(self.session, spec=Triplet(distance="euclidean", swap=True),
                             margin=.6, device=self.device)
        self.assertIn("euclidean", repr(module))
        source = [torch.randn(5, 4, device=self.device, requires_grad=True) for _ in range(3)]
        out = module.aligned(*source, report=True)
        anchor, positive, negative = [v.detach().cpu().requires_grad_() for v in source]
        ref = torch.nn.functional.triplet_margin_loss(anchor, positive, negative, margin=.6, swap=True, eps=0.)
        self.check_close(out.loss, ref)
        out.loss.backward()
        ref.backward()
        for inp, expected in zip(source, (anchor, positive, negative)):
            self.check_close(inp.grad, expected.grad)
        ids = torch.tensor([2, 2, 1, 1, 2])
        self.assertEqual(module(source[0], ids).ndim, 0)

    def test_weights_only(self):
        x = torch.randn(4, 5)
        w = torch.ones(4, requires_grad=True)
        ids = torch.tensor([2, 2, 1, 1])
        y = Triplet(reduction="sum")(self.session, x, torch.tensor(.6), labels=ids, weights=w, report=True)
        y.loss.backward()
        self.check_close(w.grad, y.unweighted)
        self.assertEqual(self.session.calls()[-1].gradients, ("weights",))

    def test_limits(self):
        spec = Triplet()
        args = example()
        ids = torch.tensor([0, 0, 1, 1, 1, 1])
        r = spec.estimate(self.session, **args, labels=ids, gradients=())
        with Session(LIBRARY, budget=Budget(staging_bytes=r.staging - 1)) as limited:
            with self.assertRaises(ResourceError):
                spec(limited, **args, labels=ids)
        with self.assertRaises(ValueError):
            Triplet(max_pairs=35)(self.session, **args, labels=ids)
        with self.assertRaises(ValueError):
            Triplet("explicit", strict=True)
        with self.assertRaises(ValueError):
            spec(self.session, **args, labels=ids[:4])
        with self.assertRaises(ValueError):
            spec.explicit()(self.session, **args, labels=ids)
        with self.assertRaises(KernelError):
            spec.explicit()(self.session, args["input"], torch.tensor(1.), tuples=torch.tensor([[2, 2, 3]]))
