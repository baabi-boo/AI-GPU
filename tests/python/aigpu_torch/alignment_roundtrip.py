# SPDX-License-Identifier: Apache-2.0
"""Compare soft dynamic time warping with exhaustive PyTorch path enumeration."""

import json
import os

import torch

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.retrieval.alignment import TimeWarp


def paths(x, y, radius, mask):
    if x < 0 or y < 0 or (radius is not None and abs(x - y) > radius):
        return
    if mask is not None and not mask[x, y]:
        return
    if x == y == 0:
        yield [(0, 0)], 0, 0
        return
    for a, b in ((1, 1), (1, 0), (0, 1)):
        for previous, u, v in paths(x - a, y - b, radius, mask):
            yield previous + [(x, y)], u + int(not b), v + int(not a)


def oracle(spec, left, right, gamma, *, left_lengths=None, right_lengths=None, mask=None,
           metric=None, weights=None, gaps=None):
    b, n, d = left.shape
    m = right.shape[1]
    x = left.double()
    delta = x[:, :, None] - right.double()[:, None]
    cells = delta.square() if spec.distance == "squared" else delta.abs()
    if metric is not None:
        cells = cells * metric.double()
    cells = cells.sum(-1)
    values = []
    history = torch.zeros(b, n, m, dtype=torch.float64)
    for row in range(b):
        l = int(left_lengths[row]) if left_lengths is not None else n
        r = int(right_lengths[row]) if right_lengths is not None else m
        feasible = list(paths(l - 1, r - 1, spec.radius, mask[row] if mask is not None else None))
        if not feasible:
            assert spec.zero_infinity or l == r == 0
            values.append(cells[row].sum() * 0.)
            continue
        costs = []
        for indexes, u, v in feasible:
            cost = sum(cells[row, i, j] for i, j in indexes)
            if gaps is not None:
                cost = cost + u * gaps[0].double() + v * gaps[1].double()
            costs.append(cost)
        stacked = torch.stack(costs)
        if gamma.detach().item() == 0.:
            position = int(stacked.detach().argmin())
            result = stacked[position]
            prob = torch.zeros_like(stacked)
            prob[position] = 1.
        else:
            log_mass = -stacked / gamma.double()
            result = -gamma.double() * log_mass.logsumexp(0)
            prob = log_mass.detach().softmax(0)
        for p, (points, _, _) in zip(prob, feasible):
            for i, j in points:
                history[row, i, j] += p
        if spec.normalize:
            result = result / (l + r)
        values.append(result)
    output = torch.stack(values)
    if weights is not None:
        output = output * weights.double()
    if spec.reduction == "sum":
        output = output.sum()
    if spec.reduction == "mean":
        output = output.mean()
    return output.float(), history.float()


def example():
    def draw(*shape):
        return torch.rand(shape, requires_grad=True)
    return dict(left=draw(2, 3, 2), right=draw(2, 4, 2), gamma=torch.tensor(.4, requires_grad=True),
                metric=draw(2), gaps=draw(2), weights=draw(2))


def run(session):
    torch.manual_seed(28)
    args = example()
    mask = torch.ones(2, 3, 4, dtype=torch.bool)
    mask[0, 1, 1] = False
    options = dict(mask=mask, left_lengths=torch.tensor([3, 2]), right_lengths=torch.tensor([4, 2]))
    spec = TimeWarp(radius=2, normalize=True)
    expected, visits = oracle(spec, **args, **options)
    device = {k: x.detach().to("aigpu:1").requires_grad_() for k, x in args.items()}
    observed = spec(session, **device, **options, report=True)
    expected.backward()
    observed.loss.backward()

    def diff(a, b):
        torch.testing.assert_close(a.cpu(), b, rtol=4.e-5, atol=4.e-6)
        return (a.detach().cpu() - b.detach()).abs().max().item()

    assert not observed.visits.requires_grad
    assert session.stats()["completed"] == 2
    assert session.calls()[0].footprint == spec.estimate(session, **device, **options, report=True, gradients=())
    assert session.calls()[1].footprint == spec.estimate(session, **device, **options, report=True)
    return dict(loss=diff(observed.loss, expected), visits=diff(observed.visits, visits), stats=session.stats(),
                gradients={k: diff(device[k].grad, v.grad) for k, v in args.items()})


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(run(session), allow_nan=False), flush=True)
