# SPDX-License-Identifier: Apache-2.0
"""Enumerate all monotone transducer paths and compare joint adjoints."""

import itertools
import json
import os

import torch
from torch.nn import functional as F

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.speech import Transcript
from aigpu_torch.speech.transducer import Edges, Transducer


def enumerate_paths(scores, frames, labels, blank, delay, windows):
    edges = []
    likelihood = []
    for times in itertools.combinations_with_replacement(range(frames), len(labels)):
        if windows and any(not a <= t < b for t, (a, b) in zip(times, windows)):
            continue
        steps = torch.zeros(2, *scores.shape[:2])
        total = scores.sum() * 0.
        pos = 0
        for t in range(frames):
            while pos < len(labels) and times[pos] == t:
                total = total + scores[t, pos, labels[pos]] - delay * t / max(1, frames - 1)
                steps[1, t, pos] = 1.
                pos += 1
            total = total + scores[t, pos, blank]
            steps[0, t, pos] = 1.
        edges.append(steps)
        likelihood.append(total)
    if not likelihood:
        return scores.sum() * 0., torch.zeros(2, *scores.shape[:2])
    logits = torch.stack(likelihood)
    marginal = (logits.detach().softmax(0)[:, None, None, None] * torch.stack(edges)).sum(0)
    return -logits.logsumexp(0), marginal


def reference(spec, targets, lengths, *, scores=None, encoder=None, predictor=None, projection=None,
              joint_bias=None, weights=None, bias=None, activation="tanh"):
    if scores is None:
        features = encoder[:, :, None, :] + predictor[:, None, :, :]
        if joint_bias is not None:
            features = features + joint_bias
        if activation == "tanh":
            features = features.tanh()
        elif activation == "silu":
            features = F.silu(features)
        elif activation == "relu":
            features = features.relu()
        scores = F.linear(features, projection)
    if spec.kind == "logits":
        scores = scores * spec.scale
        if bias is not None:
            scores = scores + bias
        if spec.cap:
            scores = spec.cap * (scores / spec.cap).tanh()
        scores = scores.log_softmax(-1)
    rows, edges = [], []
    for i, n in enumerate(targets.lengths.tolist()):
        bounds = None
        if targets.first is not None:
            bounds = list(zip(targets.first[i, :n].tolist(), targets.stop[i, :n].tolist()))
        mass, posterior = enumerate_paths(scores[i], int(lengths[i]), targets.labels[i, :n].tolist(),
                                          spec.blank, spec.delay, bounds)
        rows.append(mass)
        edges.append(posterior)
    loss = torch.stack(rows)
    if weights is not None:
        loss = loss * weights
    if spec.reduction == "mean":
        loss = (loss / targets.lengths.clamp_min(1)).mean()
    elif spec.reduction == "batch_mean":
        loss = loss.mean()
    elif spec.reduction == "sum":
        loss = loss.sum()
    return Edges(loss, *torch.stack(edges, dim=1))


def operands(b=2, t=4, s=2, c=4, h=3):
    def draw(*shape):
        return (.5 * torch.randn(*shape)).requires_grad_()
    return dict(encoder=draw(b, t, h), predictor=draw(b, s + 1, h), projection=draw(c, h),
                joint_bias=draw(h), weights=torch.rand(b, requires_grad=True), bias=draw(c))


def run(session):
    torch.manual_seed(87)
    spec = Transducer(blank=2, reduction="sum", scale=.8, cap=1.5, delay=.3, stride=2)
    t = Transcript.padded(torch.tensor([[1, 1]]), first=torch.tensor([[0, 1]]), stop=torch.tensor([[3, 3]]))
    lengths = torch.tensor([3])
    source = operands(1, 3, 2, 3, 2)
    expected = reference(spec, t, lengths, **source, activation="silu")
    args = {k: x.detach().to("aigpu:1").requires_grad_() for k, x in source.items()}
    controls = dict(targets=t, input_lengths=lengths, activation="silu", **args)
    observed = spec.joint(session, **controls, posterior=True)
    expected.loss.backward()
    observed.loss.backward()

    def error(a, b):
        torch.testing.assert_close(a.cpu(), b, rtol=4.e-5, atol=4.e-6)
        return (a.detach().cpu() - b.detach()).abs().max().item()

    gradients = {k: error(args[k].grad, x.grad) for k, x in source.items()}
    assert session.stats()["completed"] == 2 and len(gradients) == 6
    assert session.calls()[0].footprint == spec.estimate_joint(session, **controls, posterior=True, gradients=())
    assert session.calls()[1].footprint == spec.estimate_joint(session, **controls)
    return dict(loss=error(observed.loss, expected.loss), blank=error(observed.blank, expected.blank),
                label=error(observed.label, expected.label), gradients=gradients, stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(run(session), allow_nan=False), flush=True)
