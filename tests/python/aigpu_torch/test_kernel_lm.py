# SPDX-License-Identifier: Apache-2.0
"""Compare the chunked B2 vocabulary head to dense PyTorch training."""

from dataclasses import replace
import json
import math

import torch
from torch import nn
import torch.nn.functional as F

from aigpu_torch.embedding import Embedding
from aigpu_torch.kernels import Budget, CrossEntropy, KernelError, ResourceError, Session
from aigpu_torch.lm import Head, Meter, Objective, Partition, Summary, linear_cross_entropy
from kernel_case import KernelCase, LIBRARY
from lm_roundtrip import dense


class VocabularyHead(KernelCase):
    def setUp(self):
        super().setUp()
        self.x = torch.randn(2, 7, 3).transpose(1, 2).requires_grad_()
        self.w = torch.randn(7, 17).T.requires_grad_()
        self.b = torch.randn(17, requires_grad=True)
        self.ids = torch.tensor([[0, -100, 12], [3, 3, 2]])
        self.samples = torch.tensor([[1., .5, 0.], [.125, 1.25, 1.]])
        self.classes = torch.rand(17)
        self.classes[3] = 0.
        self.terms = dict(scale=.75, smoothing=.11, cap=2.5, z_loss=.013)
        self.diagnostics = dict(logits=True, prediction=True, log_partition=True)

    def test_dense_agreement(self):
        values = dict(x=self.x, w=self.w, b=self.b, y=self.ids, c=self.classes, s=self.samples)
        for mode in ("mean", "none", "sum", "label_mean", "sample_mean"):
            ce = CrossEntropy(mode, **self.terms)
            for chunk in (0, 1, 7, 16, 17):
                def native(x, w, b, y, c, s):
                    return linear_cross_entropy(self.session, x, w, y, b, chunk=chunk, reduction=mode,
                                                class_weights=c, sample_weights=s, **self.terms)

                def reference(x, w, b, y, c, s):
                    return dense(ce, x, w, y, b, class_weights=c, sample_weights=s)[0]

                with self.subTest(reduction=mode, chunk=chunk):
                    self.compare(values, reference, native)

    def test_diagnostics(self):
        ce = CrossEntropy(**self.terms)
        op = Objective(ce, 3)
        controls = dict(class_weights=self.classes, sample_weights=self.samples)
        result = op.classify(self.session, self.x, self.w, self.ids, self.b, **self.diagnostics, **controls)
        loss, scores, log_z, nll, denom = dense(ce, self.x, self.w, self.ids, self.b, **controls)
        self.check_close(loss, result.loss)
        self.check_close(scores, result.logits)
        self.check_close(log_z, result.log_partition)
        self.assertTrue(torch.equal(scores.argmax(-1), result.predictions.long()))
        self.assertFalse(result.logits.requires_grad)
        self.assertFalse(result.log_partition.requires_grad)
        self.assertEqual(result.diagnostics.nbytes, 6 * (17 + 2) * 4)
        summary = result.summary
        self.assertEqual((summary.loss.active, summary.loss.ignored), (5, 1))
        self.assertAlmostEqual(summary.loss.denominator, denom.item(), places=6)
        self.assertAlmostEqual(summary.hard_nll, nll.item(), places=5)
        self.assertAlmostEqual(summary.perplexity, math.exp(nll.item() / 5), delta=1e-4)
        self.assertAlmostEqual(summary.bits_per_token, nll.item() / (5 * math.log(2)), places=5)
        self.assertAlmostEqual(summary.accuracy, (scores.argmax(-1) == self.ids).sum().item() / 5)
        json.dumps(summary.as_record(), allow_nan=False)
        result.loss.backward()
        self.assertIsNotNone(self.x.grad)

    def test_repeated_labels_ignored_and_zero_denominator(self):
        for labels in (self.ids.new_full(self.ids.shape, -100), self.ids.new_full(self.ids.shape, 3)):
            x = self.x.detach().requires_grad_()
            for split in (None, Partition(max_tokens=2)):
                head = Head(self.session, 7, 17, class_weights=self.classes,
                            objective=Objective(CrossEntropy(**self.terms)), partition=split)
                result = head.classify(x, labels, prediction=True)
                self.assertEqual(result.loss.item(), 0.)
                self.assertEqual(result.summary.loss.denominator, 0.)
                if labels[0, 0] == -100:
                    self.assertIsNone(result.summary.perplexity)
                    self.assertIsNone(result.summary.accuracy)
                else:
                    self.assertGreater(result.summary.hard_nll, 0.)
                result.loss.backward()
                self.assertFalse(x.grad.count_nonzero().item())
                self.assertFalse(head.weight.grad.count_nonzero().item())

    def test_chunks_and_peak(self):
        w = torch.randn(541, 7, requires_grad=True)
        x = torch.randn(4, 16, 7, requires_grad=True)
        labels = torch.randint(541, (4, 16))
        op = Objective()
        budget = op.estimate(self.session, x, w, labels)
        self.assertEqual((budget.chunk, budget.blocks), (256, 3))
        self.assertEqual(budget.dense_score_bytes, 64 * 541 * 4)
        with_logits = op.estimate(self.session, x, w, labels, logits=True)
        self.assertEqual(with_logits.backward, budget.backward)
        self.assertEqual(with_logits.forward.outputs - budget.forward.outputs, budget.dense_score_bytes)
        self.assertGreater(budget.peak_staging, budget.forward.staging)
        self.assertEqual(budget.peak_device, 0)
        small = Objective(chunk=4).estimate(self.session, x, w, labels)
        self.assertLess(small.peak_staging, budget.peak_staging)
        one = Objective(chunk=4).estimate(self.session, x[:, :1], w, labels[:, :1])
        with Session(LIBRARY, budget=Budget(staging_bytes=one.peak_staging)) as tiny:
            partition = Partition(candidates=[4, 1, 4])
            picked = partition.estimate(tiny, op, x, w, labels)
            self.assertLessEqual(picked.peak_staging, one.peak_staging)
            self.assertGreater(picked.calls, 1)
            self.assertEqual(sum(p.stop - p.start for p in picked.slices()), labels.numel())
            self.assertEqual(tiny.stats()["attempted"], 0)
            with self.assertRaises(ResourceError):
                op.estimate(tiny, x, w, labels)
            result = partition(tiny, op, x, w, labels)
            self.check_close(result, F.cross_entropy((x @ w.T).flatten(0, 1), labels.flatten()))
            result.backward()
            self.assertEqual(tiny.stats()["completed"], picked.calls * 2)
        with Session(LIBRARY, budget=Budget(staging_bytes=16)) as impossible:
            with self.assertRaises(ResourceError):
                Partition().estimate(impossible, op, x, w, labels)
            self.assertEqual(impossible.stats()["attempted"], 0)

    def test_partitioned_uneven_tokens(self):
        for mode in ("mean", "none", "sample_mean", "label_mean", "sum"):
            ce = CrossEntropy(mode, **self.terms)
            objective = Objective(ce, 6)
            split = Partition(max_tokens=4)
            x = self.x.detach().to(self.device).requires_grad_()
            w = self.w.detach().to(self.device).requires_grad_()
            b = self.b.detach().to(self.device).requires_grad_()
            labels = self.ids.to(self.device)
            controls = dict(sample_weights=self.samples.to(self.device),
                            class_weights=self.classes.to(self.device))
            plan = split.estimate(self.session, objective, x, w, labels, b, **controls)
            self.assertEqual((plan.chunk, plan.tile, plan.calls), (6, 4, 2))
            self.assertIsNotNone(plan.tail)
            actual = split.classify(self.session, objective, x, w, labels, b, **self.diagnostics, **controls)
            expected, logits, log_z, _, _ = dense(
                ce, self.x, self.w, self.ids, self.b,
                sample_weights=self.samples, class_weights=self.classes)
            self.check_close(actual.loss, expected)
            self.check_close(actual.logits, logits)
            self.check_close(actual.log_partition, log_z)
            self.assertTrue(torch.equal(actual.predictions.long(), logits.argmax(-1)))
            upstream = torch.randn_like(expected)
            grad = torch.autograd.grad(expected, (self.x, self.w, self.b), upstream)
            actual.loss.backward(upstream.to(self.device))
            for parameter, ref in zip((x, w, b), grad, strict=True):
                self.check_close(parameter.grad, ref)

    def test_partitioned_half_gradient_cancellation(self):
        split = Partition(max_tokens=1)
        op = Objective(CrossEntropy(reduction="sum", scale=8.))
        for device in ("cpu", self.device):
            for dtype in (torch.float16, torch.bfloat16):
                for states, labels, scale in (
                        ([32768., 32768.], [0, 1], 1.),
                        ([4096., 1., 4096.], [0, 0, 1], 1.),
                        ([1., 1.], [0, 1], 262144.)):
                    x = torch.tensor(states, device=device, dtype=dtype).unsqueeze(1)
                    target = torch.tensor(labels, device=device)
                    w = torch.zeros(2, 1, dtype=dtype, requires_grad=True, device=device)
                    bias = torch.zeros(2, dtype=dtype, requires_grad=True, device=device)
                    weights = torch.full_like(target, scale, dtype=torch.float32)
                    whole = op(self.session, x, w, target, bias, sample_weights=weights)
                    parts = split(self.session, op, x, w, target, bias, sample_weights=weights)
                    ref = torch.autograd.grad(whole, (w, bias))
                    observed = torch.autograd.grad(parts, (w, bias))
                    for actual, expected in zip(observed, ref, strict=True):
                        self.check_close(actual, expected, atol=0., rtol=0.)

    def test_projection_rejects_implicit_narrowing(self):
        head = Head(self.session, 7, 17)
        for dtype in (torch.long, torch.float64, torch.complex64):
            with self.assertRaises(ValueError):
                head.project(self.x.to(dtype))
        with self.assertRaises(ValueError):
            head.double().project(self.x)

    def test_ignore_index_before_narrowing(self):
        labels = self.ids.clone()
        labels[0, 1] = 1 << 34
        op = Objective(CrossEntropy(ignore_index=1 << 34))
        self.check_close(op(self.session, self.x, self.w, labels),
                         Objective()(self.session, self.x, self.w, self.ids))
        self.assertEqual(labels[0, 1].item(), 1 << 34)
        for invalid in (-1, 17, 1 << 32, (1 << 32) - 1):
            labels[0, 1] = invalid
            with self.assertRaises(ValueError):
                op(self.session, self.x, self.w, labels)
        scalar = Objective(CrossEntropy(reduction="none"))
        result = scalar(self.session, self.x[0, 1], self.w, self.ids[0, 0].int())
        self.assertEqual(result.shape, ())
        self.check_close(result, F.cross_entropy(self.x[0, 1] @ self.w.T, self.ids[0, 0]))

    def test_tied_embedding_and_head(self):
        embedding = Embedding(self.session, 17, 7)
        layer = Head.from_embedding(self.session, embedding, bias=True, partition=Partition(max_tokens=2))
        self.assertIs(layer.weight, embedding.weight)
        ids = self.ids.clamp_min(0)
        states = embedding(ids)
        answer = layer.next_token(states, ids, sample_weights=self.samples)
        answer.loss.backward()
        weight = embedding.weight.detach().clone().requires_grad_()
        expected = dense(layer.objective.criterion, F.embedding(ids, weight)[:, :-1], weight, ids[:, 1:],
                         layer.bias, sample_weights=self.samples[:, 1:])[0]
        expected.backward()
        self.check_close(answer.loss, expected)
        self.check_close(weight.grad, layer.weight.grad)
        self.assertEqual(layer.estimate(states, ids).calls, 3)
        with self.assertRaises(ValueError):
            Head.from_embedding(self.session, nn.Embedding(3, 4, sparse=True))
        with self.assertRaises(ValueError):
            Head.from_embedding(self.session, nn.Embedding(3, 4, max_norm=1.))

    def test_project_and_leaf_selection(self):
        original = nn.Linear(7, 17, dtype=torch.float16).eval()
        original.weight.requires_grad_(False)
        criterion = CrossEntropy(scale=.625, cap=3.)
        head = Head.from_linear(self.session, original, objective=Objective(criterion))
        self.assertFalse(head.training)
        self.assertIs(head.bias, original.bias)
        self.assertIs(head.weight, original.weight)
        x = self.x.detach().half()
        projected = head(x)
        dense_loss, expected, *_ = dense(criterion, x, original.weight, self.ids, original.bias)
        self.check_close(projected, expected)
        actual = head(x, self.ids)
        actual.backward()
        self.check_close(actual, dense_loss)
        self.assertIsNone(original.weight.grad)
        self.assertEqual(original.bias.grad.dtype, torch.float16)
        frozen = Head(self.session, 7, 17, bias=True, objective=Objective(criterion, 5))
        frozen.load_state_dict(head.state_dict())
        self.check_close(frozen(x), expected)
        with self.assertRaises(ValueError):
            frozen.set_extra_state(Head(self.session, 7, 17).get_extra_state())

    def test_statistics_merge(self):
        op = Objective(CrossEntropy(**self.terms))
        total = op.classify(self.session, self.x, self.w, self.ids, class_weights=self.classes)
        meter = Meter()
        for row in (0, 1):
            part = op.classify(self.session, self.x[row], self.w, self.ids[row],
                               class_weights=self.classes)
            meter.update(part.summary)
            if not row:
                saved = json.loads(json.dumps(meter.state_dict()))
                meter.reset()
                meter.load_state_dict(saved)
        self.assertEqual(meter.batches, 2)
        self.assertAlmostEqual(total.summary.mean_nll, meter.summary.mean_nll)
        self.assertAlmostEqual(total.summary.loss.objective, meter.summary.loss.objective)
        self.assertEqual(total.summary.accuracy, meter.summary.accuracy)
        broken = meter.state_dict()
        broken["summary"]["loss"]["active"] = 0
        with self.assertRaises(ValueError):
            meter.load_state_dict(broken)
        self.assertEqual(meter.batches, 2)
        other = op.with_reduction("sum").classify(self.session, self.x, self.w, self.ids)
        with self.assertRaises(ValueError):
            Summary.merge((other.summary, meter.summary))
        meter.load_state_dict(Meter().state_dict())
        self.assertIsNone(meter.summary)

    def test_rejection_and_recovery(self):
        op = Objective()
        for invalid in (self.ids.double(), self.ids[:, 1:], self.ids.to(self.device)):
            with self.assertRaises(ValueError):
                op(self.session, self.x, self.w, invalid)
        with self.assertRaises(ValueError):
            op(self.session, self.x, self.w, self.ids, class_weights=self.classes.requires_grad_())
        with self.assertRaises(ValueError):
            op.estimate(self.session, self.x, self.w, self.ids, gradients=["labels"])
        with self.assertRaises(ValueError):
            Objective(chunk=18)(self.session, self.x, self.w, self.ids)
        with self.assertRaises(KernelError):
            op(self.session, self.x, self.w, self.ids, sample_weights=-self.samples)
        with self.assertRaises(KernelError):
            op(self.session, self.x * float("inf"), self.w, self.ids)
        result = op(self.session, self.x, self.w, self.ids)
        self.assertTrue(result.isfinite())
        with torch.no_grad():
            self.w[0, 0] = 2.
        with self.assertRaisesRegex(RuntimeError, "inplace"):
            result.backward()
