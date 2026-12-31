# SPDX-License-Identifier: Apache-2.0
"""Mixed-ID retrieval, ranking metrics and cross-batch negatives."""

from itertools import product
import math

import torch
from torch.nn import functional as F

from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.retrieval import Contrast, DROP, NEGATIVE, labels
from aigpu_torch.retrieval.training import ContrastiveLoss, MemoryBank, PairedProjection
from contrast_roundtrip import example, oracle, run
from kernel_case import KernelCase, LIBRARY


class PairObjectives(KernelCase):
    def test_live_client(self):
        run(self.session)

    def test_diagonal(self):
        values = example(5, 5)
        y = Contrast("dot")(self.session, values["left"], values["right"], values["scale"])
        logits = (values["left"] @ values["right"].T) * values["scale"]
        ids = torch.arange(5)
        ref = (F.cross_entropy(logits, ids) + F.cross_entropy(logits.T, ids)) / 2
        self.check_close(y, ref)

    def test_multipositive(self):
        ids = dict(left_ids=labels(torch.tensor([1, -1, 1, -100, 2, 4])),
                   right_ids=labels(torch.tensor([2, 3, 2, 1, -100])))
        for mode, target, reduction in product(("cosine", "distance", "dot"), ("uniform", "set"), ("mean", "sum")):
            args = example(6, 5, 7)
            spec = Contrast(mode, target, reduction, .7, .8, margin=.7, smoothing=.15)
            actual = spec(self.session, **args, **ids, report=True)
            expected = oracle(spec, **args, **ids)
            for a, b in zip((actual.loss, actual.left.data, actual.right.data), expected):
                self.check_close(a, b)
            variables = tuple(args.values())
            for g, h in zip(torch.autograd.grad(-.8 * actual.loss, variables),
                            torch.autograd.grad(-.8 * expected[0], variables)):
                self.check_close(g, h)

    def test_epsilon(self):
        left = torch.ones(1, 2, requires_grad=True)
        right = torch.tensor([[1., 1.], [0., 0.]])
        loss = Contrast(epsilon=2.**-80, left_factor=1., right_factor=0.)(
            self.session, left, right, torch.tensor(1.), left_ids=torch.tensor([0]), right_ids=torch.arange(2))
        loss.backward(torch.tensor(2.**80))
        self.check_close(left.grad, torch.full_like(left, -1. / (4. * (1. + math.e))))

    def test_ties_and_ranks(self):
        x = torch.ones(4, 2)
        out = Contrast("dot")(self.session, x, x, torch.tensor(1.), report=True)
        self.assertEqual(out.left.winner.tolist(), [0] * 4)
        self.assertEqual(out.right.rank.tolist(), [1, 2, 3, 4])
        self.assertEqual(out.left.recall(1).item(), .25)
        self.assertEqual(out.left.recall(2).item(), .5)
        self.assertAlmostEqual(out.right.reciprocal_rank().item(), (1 + .5 + 1/3 + .25) / 4)
        self.assertEqual(out.left.summary()["matched"], 4)
        self.assertEqual(out.left.positives.tolist(), [1] * 4)
        self.check_close(out.right.confidence, torch.full((4,), .25))
        self.assertFalse(out.left.data.requires_grad)

    def test_empty_and_strict(self):
        ids = dict(left_ids=torch.tensor([DROP, 1, 1]), right_ids=torch.tensor([2, NEGATIVE, 2, DROP]))
        args = example()
        out = Contrast()(self.session, **args, **ids, report=True)
        self.assertEqual(out.left.summary()["matched"], 0)
        self.assertEqual(out.right.summary()["mean_positive_mass"], 0.)
        self.assertEqual(out.left.winner[0].item(), -1)
        out.loss.backward()
        self.assertTrue(all(not x.grad.any() for x in args.values()))
        with self.assertRaises(KernelError):
            Contrast(strict=True)(self.session, **args, **ids)

    def test_labels(self):
        ids = labels(torch.tensor([0, -1, 1, -100], dtype=torch.int32, device=self.device))
        self.assertEqual(ids.cpu().tolist(), [0, NEGATIVE, 1, DROP])
        self.assertEqual(str(ids.device), self.device)
        for wrong in ([-2], [2**32], [DROP], [NEGATIVE]):
            with self.assertRaises(ValueError):
                labels(torch.tensor(wrong))
        with self.assertRaises(ValueError):
            labels(torch.tensor([1]), negative_index=-100)

    def test_deferred_indices(self):
        inputs = example(4, 4)
        spec = Contrast()
        ids = dict(left_ids=torch.arange(4), right_ids=torch.arange(4))
        cost = spec.estimate(self.session, **inputs, **ids, gradients=())
        with Session(LIBRARY, budget=Budget(staging_bytes=cost.staging - 1)) as session:
            with self.assertRaises(ResourceError):
                spec(session, **inputs, **ids)
        with self.assertRaises(ValueError):
            spec(self.session, **inputs, left_ids=torch.arange(4), right_ids=torch.tensor([0, 1, -1, 2]))

    def test_selective_adjoint(self):
        for name in example():
            args = {k: v.detach().requires_grad_(k == name) for k, v in example(4, 4).items()}
            spec = Contrast("distance")
            y = spec(self.session, **args)
            y.backward()
            z, *_ = oracle(spec, **args)
            expected, = torch.autograd.grad(z, args[name])
            self.check_close(args[name].grad, expected)
            self.assertEqual(self.session.calls()[-1].gradients, (name,))

    def test_projection(self):
        for tied, dtype in product((True, False), (torch.float32, torch.float16)):
            width = 5 if tied else 3
            model = PairedProjection(self.session, 5, width, 7, tied=tied, dtype=dtype, device=self.device,
                                     learn_metric=True, bias=True)
            left = torch.randn(4, 5, device=self.device, dtype=dtype)
            right = torch.randn(4, width, device=self.device, dtype=dtype)
            result = model(left, right, report=True)
            result.loss.backward()
            self.assertTrue(all(torch.isfinite(p.grad).all().item() for p in model.parameters()))
            self.assertEqual(model.right is None, tied)
            self.assertIn("max_scale", repr(model.objective))
            self.assertEqual(result.left.summary()["matched"], 4)

    def test_rejections(self):
        for args in (dict(similarity="dot", epsilon=1.), dict(left_factor=0., right_factor=0.),
                     dict(smoothing=1.01), dict(margin=-.1), dict(positives="max")):
            with self.assertRaises(ValueError):
                Contrast(**args)
        for kw in (dict(), dict(left_ids=torch.arange(3))):
            with self.assertRaises(ValueError):
                Contrast()(self.session, **example(), **kw)
        with self.assertRaises(ValueError):
            Contrast(max_pairs=11)(self.session, **example())
        with self.assertRaises(ValueError):
            PairedProjection(self.session, 3, 2, 4, tied=True)
        with self.assertRaises(ValueError):
            ContrastiveLoss(self.session, 3, temperature=.001)
        projection = PairedProjection(self.session, 3, 3, 4, tied=True, dtype=torch.float16)
        with self.assertRaises(ValueError):
            projection(torch.ones(2, 3, dtype=torch.long), torch.ones(2, 3))
        self.assertFalse(self.session.calls())

    def test_scale_extremes(self):
        x = ContrastiveLoss(self.session, 2, max_scale=100.)
        for logit in (-1.e4, 1.e4):
            with torch.no_grad():
                x.log_scale.fill_(logit)
            y = x.scale
            self.assertTrue(0 < y.item() <= 100.)
            y.backward()
            self.assertEqual(x.log_scale.grad.item(), 0.)


class Queues(KernelCase):
    def test_order(self):
        bank = MemoryBank(5, 2, device=self.device)
        history = []
        for size in (2, 1, 2, 3, 7, 1, 11):
            rows = torch.randn(size, 2, device=self.device)
            ids = torch.randint(0, 8, (size,))
            if size > 1:
                ids[0] = DROP
            bank.push(rows, ids)
            history.extend((rows[i], key) for i, key in enumerate(ids.tolist()) if key != DROP)
            history = history[-5:]
            snap = bank.snapshot()
            self.assertEqual(snap.size, len(history))
            self.assertEqual(snap.ids.cpu().tolist(), [k for _, k in history])
            self.check_close(snap.values, torch.stack([r for r, _ in history]))
            self.check_close(bank.snapshot(2).values, snap.values[-2:])
        restored = MemoryBank(5, 2)
        restored.load_state_dict(bank.state_dict())
        self.check_close(restored.snapshot().values, bank.snapshot().values)
        self.assertEqual(bank.snapshot(0).size, 0)
        bank.clear()
        self.assertEqual(len(bank), 0)
        self.assertEqual(bank.snapshot().size, 0)

    def test_train(self):
        spec = Contrast(left_factor=1., right_factor=0.)
        objective = ContrastiveLoss(self.session, 3, spec=spec)
        bank = MemoryBank(5, 3)
        x = torch.randn(2, 3, requires_grad=True)
        y = torch.randn(2, 3, requires_grad=True)
        old = torch.randn(3, 3, requires_grad=True)
        bank.push(old)
        out = bank(objective, x, y)
        expected, *_ = oracle(spec, x, torch.cat((y, old.detach())), objective.scale,
                              left_ids=torch.arange(2), right_ids=torch.tensor([0, 1] + [NEGATIVE] * 3))
        self.check_close(out, expected)
        bank.push(y)
        out.backward()
        self.assertIsNone(old.grad)
        for value, desired in zip((x, y), torch.autograd.grad(expected, (x, y))):
            self.check_close(value.grad, desired)

    def test_explicit_labels(self):
        spec = Contrast(left_factor=1., right_factor=0., positives="set")
        objective = ContrastiveLoss(self.session, 3, spec=spec, learn_scale=False)
        bank = MemoryBank(5, 3)
        bank.push(torch.randn(2, 3), torch.tensor([4, 7]))
        result = bank(objective, torch.randn(2, 3), torch.randn(3, 3), query_ids=torch.tensor([3, 7]),
                      candidate_ids=torch.tensor([1, 3, 7]), report=True)
        self.assertEqual(result.left.positives.tolist(), [1, 2])
        self.assertFalse(result.loss.requires_grad)

    def test_invalid_updates(self):
        bank = MemoryBank(2, 2)
        bank.push(torch.ones(1, 2))
        with self.assertRaises(ValueError):
            bank.push(torch.zeros(2, 2), torch.tensor([0, -2]))
        with self.assertRaises(ValueError):
            bank.push(torch.full((2, 2), float("nan")))
        with self.assertRaises(ValueError):
            bank.push(torch.tensor([[float("nan"), 1.], [1., 2.], [3., 4.]]))
        self.check_close(bank.snapshot().values, torch.ones(1, 2))
        with self.assertRaises(ValueError):
            bank(ContrastiveLoss(self.session, 2), torch.randn(2, 2), torch.randn(2, 2))
        bank.cursor[0] = -1
        with self.assertRaises(ValueError):
            bank.snapshot()
