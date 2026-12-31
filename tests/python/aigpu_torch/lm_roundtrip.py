# SPDX-License-Identifier: Apache-2.0
"""Independent dense oracle for B2 chunked vocabulary projections."""

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels import CrossEntropy, Session
from aigpu_torch.lm import Head, Objective


def dense(criterion, input, weight, labels, bias=None, *, class_weights=None, sample_weights=None):
    scores = input.float() @ weight.float().T * criterion.scale
    if bias is not None:
        scores = scores + bias.float()
    if criterion.cap:
        scores = (scores / criterion.cap).tanh() * criterion.cap
    classes = scores.shape[-1]
    active = labels != criterion.ignore_index if criterion.ignore_index is not None else torch.ones_like(
        labels, dtype=torch.bool)
    index = torch.where(active, labels, 0).long()
    partition = torch.logsumexp(scores, dim=-1)
    nll = -scores.log_softmax(-1).gather(-1, index.unsqueeze(-1)).squeeze(-1)
    ce = F.cross_entropy(scores.reshape(-1, classes), index.reshape(-1), reduction="none",
                         weight=class_weights, label_smoothing=criterion.smoothing).view(index.shape)
    penalty = partition.square() * criterion.z_loss
    samples = active.float()
    if sample_weights is not None:
        samples = samples * sample_weights
    rows = (ce + penalty) * samples
    denominator = samples.new_tensor(1.)
    if criterion.reduction == "none":
        result = rows
    else:
        if criterion.reduction == "mean":
            denominator = active.float().sum()
        elif criterion.reduction == "sample_mean":
            denominator = samples.sum()
        elif criterion.reduction in ("label_mean", None):
            denominator = (samples * class_weights[index] if class_weights is not None else samples).sum()
        result = rows.sum() / denominator if denominator.item() else rows.sum() * 0.
    return result, scores, partition, nll[active].sum(), denominator


def compare(x, y):
    a, b = x.detach().cpu(), y.detach().cpu()
    torch.testing.assert_close(a, b, rtol=3e-5, atol=2e-6)
    return (a - b).abs().max().item()


def train(session):
    torch.manual_seed(612)
    x = torch.randn(2, 2, 4, requires_grad=True)
    labels = torch.tensor([[3, 0], [-100, 2]])
    samples = torch.tensor([[1., .5], [.25, .75]])
    classes = torch.tensor([1.25, .25, 1., .75, 1.])
    spec = Objective(CrossEntropy(scale=.75, cap=3., smoothing=.04, z_loss=.01), 2)
    head = Head(session, 4, 5, objective=spec, bias=True, device="aigpu:1", class_weights=classes)
    data = x.detach().to("aigpu:1").requires_grad_()
    reference = [p.detach().cpu().requires_grad_() for p in head.parameters()]
    errors = []
    losses = []
    for _ in range(2):
        head.zero_grad()
        data.grad = x.grad = None
        for item in reference:
            item.grad = None
        weight, bias = reference
        result = head.classify(data, labels.to("aigpu:1"), sample_weights=samples.to("aigpu:1"),
                               log_partition=True, prediction=True)
        expected, scores, log_z, hard, _ = dense(
            spec.criterion, x, weight, labels, bias, class_weights=classes, sample_weights=samples)
        result.loss.backward()
        expected.backward()
        if result.logits is not None or not torch.equal(result.predictions.long(), scores.argmax(-1)):
            raise AssertionError("vocabulary diagnostic mismatch")
        losses.append(result.loss.item())
        error = max(compare(result.loss, expected), compare(data.grad, x.grad),
                    compare(result.log_partition, log_z), abs(result.summary.hard_nll - hard.item()))
        with torch.no_grad():
            for param, oracle in zip(head.parameters(), reference, strict=True):
                error = max(error, compare(param.grad, oracle.grad))
                param.add_(param.grad, alpha=-.125)
                oracle.add_(oracle.grad, alpha=-.125)
                error = max(error, compare(param, oracle))
        errors.append(error)
    if losses[-1] >= losses[0] or max(errors) > 1.e-5:
        raise AssertionError((losses, errors))
    return dict(losses=losses, errors=errors, stats=session.stats())


def main():
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(train(session), allow_nan=False))


if __name__ == "__main__":
    main()
