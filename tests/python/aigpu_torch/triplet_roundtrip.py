# SPDX-License-Identifier: Apache-2.0
"""Exhaustively mine small batches and compare against native sparse pullbacks."""

import json
import os

import torch

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.retrieval import DROP, NEGATIVE
from aigpu_torch.retrieval.triplet import Triplet


def oracle(spec, input, margin, labels=None, groups=None, tuples=None, metric=None, weights=None):
    x = input.double()
    if spec.epsilon:
        x = x / (x.square().sum(1, keepdim=True) + spec.epsilon).sqrt()
    delta = x[:, None] - x[None]
    components = delta.abs() if spec.distance == "manhattan" else delta.square()
    if metric is not None:
        components = components * metric.double()
    distances = components.sum(2)
    if spec.distance == "euclidean":
        # Mask zero entries before the square root, including self
        # pairs, which use an exact zero slope in the native API.
        mask = distances > 0
        distances = torch.where(mask, torch.where(mask, distances, 1.).sqrt(), 0.)
    costs = distances.detach().tolist()
    n = len(x)

    def choose(i):
        if tuples is not None:
            return tuples[i].tolist() if tuples[i, 0] != DROP else None
        if labels[i] >= NEGATIVE:
            return None
        positives = [j for j in range(n) if j != i and labels[j] == labels[i]
                     and (groups is None or groups[j] != groups[i])]
        negatives = [j for j in range(n) if labels[j] != labels[i] and labels[j] != DROP]
        if not positives or not negatives:
            return None
        p = max(positives, key=costs[i].__getitem__)

        def distance(k):
            return min(costs[i][k], costs[p][k]) if spec.swap else costs[i][k]

        if spec.mining == "hard":
            return i, p, min(negatives, key=distance)
        beyond = [k for k in negatives if distance(k) > costs[i][p]]
        if beyond:
            return i, p, min(beyond, key=distance)
        if spec.mining == "semi":
            return i, p, max(negatives, key=distance)
        return None

    total = x.sum() * 0.
    report = []
    count = 0
    for i in range(n if tuples is None else len(tuples)):
        selected = choose(i)
        if selected is None:
            report.append([-1, -1, -1, 0, 0, 0, 0, 0])
            continue
        a, p, neg = selected
        swap = spec.swap and costs[p][neg] < costs[a][neg]
        pos_cost = distances[a, p]
        neg_cost = distances[p if swap else a, neg]
        z = pos_cost - neg_cost + (margin[i] if margin.ndim else margin)
        y = z.relu() if not spec.temperature else torch.nn.functional.softplus(z / spec.temperature) * spec.temperature
        active = bool(spec.temperature or z.detach() > 0.)
        report.append([a, p, neg, int(swap), float(pos_cost.detach()), float(neg_cost.detach()),
                       float(y.detach()), int(active)])
        total = total + y * (1. if weights is None else weights[i])
        count += int(active or spec.reduction != "active_mean")
    if count and spec.reduction != "sum":
        total = total / count
    return total.float(), torch.tensor(report, dtype=torch.float32)


def example():
    return dict(input=torch.randn(6, 3, requires_grad=True), margin=torch.rand(6, requires_grad=True),
                metric=torch.rand(3, requires_grad=True), weights=torch.rand(6, requires_grad=True))


def run(session):
    torch.manual_seed(175)
    values = example()
    spec = Triplet("semi", "euclidean", temperature=.2, swap=True, epsilon=.01)
    controls = dict(labels=torch.tensor([0, 1, 0, 1, 1, NEGATIVE]), groups=torch.tensor([1, 2, 3, 3, 3, 4]))
    device = {k: v.detach().to("aigpu:1").requires_grad_() for k, v in values.items()}
    loss, report = oracle(spec, **values, **controls)
    actual = spec(session, **device, **controls, report=True)
    loss.backward()
    actual.loss.backward()

    def diff(a, b):
        torch.testing.assert_close(a.cpu(), b, rtol=3.e-5, atol=4.e-6)
        return (a.detach().cpu() - b.detach()).abs().max().item()

    assert session.stats()["completed"] == 2
    assert session.calls()[0].footprint == spec.estimate(session, **device, **controls, report=True, gradients=())
    assert session.calls()[1].footprint == spec.estimate(session, **device, **controls, report=True)
    return dict(loss=diff(actual.loss, loss), report=diff(actual.report, report), stats=session.stats(),
                gradients={k: diff(device[k].grad, v.grad) for k, v in values.items()})


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(run(session), allow_nan=False), flush=True)
