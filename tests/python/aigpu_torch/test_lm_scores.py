# SPDX-License-Identifier: Apache-2.0
"""Language-model likelihoods, prompt boundaries and comparison gradients."""

from dataclasses import replace

import torch
import torch.nn.functional as F

from aigpu_torch.kernels import CrossEntropy
from aigpu_torch.lm import (
    Head, Objective, Pairs, Partition, Preference, continuation_labels, score,
)
from aigpu_torch.qkv import Documents
from kernel_case import KernelCase


class Likelihoods(KernelCase):
    def setUp(self):
        super().setUp()
        self.docs = Documents([[4, 3], [2, 3]], time=8)
        self.ids = self.docs.assemble([torch.randint(13, (n,)) for n in [4, 3, 2, 3]])
        self.labels = continuation_labels(self.ids, self.docs, [2, 0, 1, 2])
        self.x = torch.randn(2, 8, 7)
        self.model = Head(self.session, 7, 13, bias=True, class_weights=torch.rand(13),
                          objective=Objective(CrossEntropy(z_loss=.05, smoothing=.1, cap=2., scale=.75)),
                          partition=Partition(max_tokens=5))

    def test_prompt_boundaries(self):
        expected = self.labels.ne(-100)
        self.assertEqual(expected[0].nonzero().flatten().tolist(), [1, 2, 4, 5])
        self.assertEqual(expected[1].nonzero().flatten().tolist(), [0, 3])
        for prompts in ([1, 2], [1, 1, 3, 2], [True, 1, 1, 1]):
            with self.assertRaises(ValueError):
                continuation_labels(self.ids, self.docs, prompts)

    def test_log_probabilities_and_totals(self):
        x = self.x.requires_grad_()
        result = score(self.model, x, self.labels, documents=self.docs, require_tokens=True)
        logits = self.model.project(x)
        reference = -F.cross_entropy(logits.transpose(1, 2), self.labels, reduction="none")
        self.check_close(result.tokens, reference)
        self.assertEqual(result.count.tolist(), [2, 2, 1, 1])
        pieces = self.docs.split(reference)
        self.check_close(result.total, torch.stack([row.sum() for row in pieces]))
        self.check_close(result.mean, result.total / result.count)
        expected_grad, = torch.autograd.grad(reference.sum(), x)
        result.total.sum().backward()
        self.check_close(x.grad, expected_grad)
        self.assertFalse(result.detached().total.requires_grad)

    def test_masks_and_inactive_sequences(self):
        observed = self.ids.clone()
        observed[:, 0] = (1 << 34) + 2
        take = self.labels.eq(-100)
        take[:, 0] = False
        take[1].fill_(False)
        result = score(self.model, self.x, observed, mask=take)
        self.assertEqual(result.count[1].item(), 0)
        self.assertEqual(result.mean[1].item(), 0.)
        with self.assertRaises(ValueError):
            score(self.model, self.x, observed, mask=take, require_tokens=True)
        with self.assertRaises(ValueError):
            score(self.model, self.x, observed)
        with self.assertRaises(ValueError):
            Preference(reference_free=True)(result, Pairs.interleaved(1))

    def test_reference_preference(self):
        pairs = Pairs([0, 2, 0], [1, 3, 3])
        model = self.model.to(self.device)
        x = self.x.to(self.device).requires_grad_()
        labels = self.labels.to(self.device)
        ref = score(model, -x, labels, documents=self.docs).detached()
        policy = score(model, x, labels, documents=self.docs)
        weights = torch.tensor([.5, 1., 0.], device=x.device)
        with self.assertRaises(ValueError):
            Preference()(policy, pairs, policy)
        for kind in ("sigmoid", "ipo", "hinge"):
            for mean in (False, True):
                beta = .5
                smoothing = .1 if kind == "sigmoid" else 0.
                loss = Preference(beta, kind, smoothing=smoothing, average=mean)
                actual = loss.compare(policy, pairs, ref, weights=weights)
                p = policy.total.detach().cpu().requires_grad_()
                terms = p - ref.total.cpu()
                if mean:
                    terms = terms / policy.count.cpu()
                diff = terms[list(pairs.chosen)] - terms[list(pairs.rejected)]
                margin = beta * diff
                if kind == "sigmoid":
                    raw = F.binary_cross_entropy_with_logits(
                        margin, torch.full_like(margin, 1. - smoothing), reduction="none")
                elif kind == "ipo":
                    raw = (diff - 1.).square()
                else:
                    raw = (1. - margin).clamp_min(0.)
                oracle = raw @ weights.cpu() / weights.cpu().sum()
                self.check_close(actual.loss, oracle)
                self.check_close(actual.margin, margin)
                self.assertEqual(actual.accuracy, (margin > 0).sum().item() / len(pairs))
                self.assertFalse(actual.margin.requires_grad)
                expected, = torch.autograd.grad(oracle, p)
                gradient, = torch.autograd.grad(actual.loss, policy.total, retain_graph=True)
                self.check_close(gradient, expected)
        actual.loss.backward()
        self.assertTrue(x.grad.isfinite().all())

    def test_sequence_sum_overflow(self):
        head = Head(self.session, 1, 2)
        with torch.no_grad():
            head.weight.copy_(torch.tensor([[0.], [2.e38]]))
        with self.assertRaises(FloatingPointError):
            score(head, torch.ones(1, 2, 1), torch.zeros(1, 2, dtype=torch.long))

    def test_reference_free_controls(self):
        scores = score(self.model, self.x, self.labels, documents=self.docs)
        pairs = Pairs.interleaved(2)
        objective = Preference(reference_free=True)
        loss = objective(scores, pairs)
        self.check_close(loss, F.softplus(
            .1 * (scores.total[1::2] - scores.total[::2])).mean())
        self.assertEqual(objective(scores, pairs, weights=torch.zeros(2)).item(), 0.)
        with self.assertRaises(ValueError):
            objective(scores, pairs, scores.detached())
        with self.assertRaises(ValueError):
            objective(scores, pairs, weights=torch.tensor([-1., 0.]))
        with self.assertRaises(ValueError):
            Pairs((0,), (0,))
        with self.assertRaises(ValueError):
            Preference(kind="ipo", smoothing=.1)
        with self.assertRaises(ValueError):
            Preference()(scores, pairs, replace(scores.detached(), count=scores.count + 1))
