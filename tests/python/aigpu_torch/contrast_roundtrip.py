# SPDX-License-Identifier: Apache-2.0
"""Dense PyTorch oracle for both directions and all floating contrastive inputs."""

import json
import os

import torch

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.retrieval import Contrast, DROP, NEGATIVE


def example(n=3, m=4, d=3):
    def draw(*shape):
        return torch.rand(shape, requires_grad=True)

    return dict(left=draw(n, d), right=draw(m, d), scale=draw(), metric=draw(d),
                left_bias=draw(n), right_bias=draw(m), left_weight=draw(n), right_weight=draw(m))


def oracle(spec, left, right, scale, metric=None, left_ids=None, right_ids=None,
           left_bias=None, right_bias=None, left_weight=None, right_weight=None):
    x, y = left.double(), right.double()
    n, m = len(x), len(y)
    if left_ids is None:
        left_ids, right_ids = torch.arange(n), torch.arange(m)
    if metric is None:
        metric = x.new_ones(x.shape[1])
    if spec.similarity == "cosine":
        x = x / (x.square().sum(1, keepdim=True) + spec.epsilon).sqrt()
        y = y / (y.square().sum(1, keepdim=True) + spec.epsilon).sqrt()
    if spec.similarity == "distance":
        scores = -.5 * ((x[:, None] - y[None]) ** 2 * metric.double()).sum(-1)
    else:
        scores = (x * metric.double()) @ y.T
    scores = scores * scale.double()

    def direction(mat, anchors, bank, weights, bias):
        rows, losses = [], []
        for i, label in enumerate(anchors):
            keep = (bank != DROP) & (label != DROP)
            pos = (bank == label) & (label < NEGATIVE)
            if not keep.any():
                rows.append([0., 0., -1., 0., 0., 0.])
                continue
            values = mat[i] - spec.margin * pos.double()
            if bias is not None:
                values = values + bias.double()
            order = values.masked_fill(~keep, -torch.inf).argsort(descending=True, stable=True)
            best = order[0]
            log_p = values.masked_fill(~keep, -torch.inf).log_softmax(0)
            top = log_p[best].detach().exp().item()
            if not pos.any():
                rows.append([0., 0., int(best), top, 0., 0.])
                continue
            rank = (pos[order].nonzero()[0, 0] + 1).item()
            mass = log_p[pos].logsumexp(0)
            loss = -mass if spec.positives == "set" else -log_p[pos].mean()
            loss = (1. - spec.smoothing) * loss - spec.smoothing * log_p[keep].mean()
            rows.append([loss.detach().item(), pos.sum().item(), best.item(), top,
                         mass.detach().exp().item(), rank])
            losses.append(loss if weights is None else loss * weights[i])
        result = sum(losses, mat.sum() * 0.)
        if losses and spec.reduction == "mean":
            result /= len(losses)
        return result, torch.tensor(rows)

    a, stats_l = direction(scores, left_ids, right_ids, left_weight, right_bias)
    b, stats_r = direction(scores.T, right_ids, left_ids, right_weight, left_bias)
    return (spec.left_factor * a + spec.right_factor * b).float(), stats_l, stats_r


def run(session):
    torch.manual_seed(94)
    spec = Contrast(smoothing=.12, margin=.05, positives="set", left_factor=.7, right_factor=.3)
    inputs = example()
    ids = dict(left_ids=torch.tensor([1, 2, 1]), right_ids=torch.tensor([1, 2, 2, NEGATIVE]))
    device = {k: v.detach().to("aigpu:1").requires_grad_() for k, v in inputs.items()}
    loss, left, right = oracle(spec, **inputs, **ids)
    observed = spec(session, **device, **ids, report=True)
    loss.backward()
    observed.loss.backward()

    def diff(a, b):
        torch.testing.assert_close(a.cpu(), b, rtol=2.e-5, atol=3.e-6)
        return (a.detach().cpu() - b.detach()).abs().max().item()

    assert session.stats()["completed"] == 2
    assert session.calls()[0].footprint == spec.estimate(session, **device, **ids, report=True, gradients=())
    assert session.calls()[1].footprint == spec.estimate(session, **device, **ids, report=True)
    return dict(loss=diff(observed.loss, loss), left=diff(observed.left.data, left),
                right=diff(observed.right.data, right), stats=session.stats(),
                gradients={k: diff(device[k].grad, v.grad) for k, v in inputs.items()})


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(run(session), allow_nan=False), flush=True)
