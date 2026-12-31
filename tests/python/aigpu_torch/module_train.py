# SPDX-License-Identifier: Apache-2.0
"""Run an end-to-end low rank update through native projections and classification."""

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch import nn as b2
from aigpu_torch.kernels import Session


def train(session, device, *, steps):
    torch.manual_seed(189)
    inputs = torch.tensor([[-1., .5, -.75], [.9, .4, .8], [.2, -.7, -.4]])
    labels = torch.tensor([0, 1, 0])
    layer = b2.Linear(session, 3, 2, bias=False, rank=2, freeze_base=True, device=device)
    with torch.no_grad():
        layer.weight.zero_()
        layer.down.copy_(torch.tensor([[1., 0., 1.], [0., 1., 0.]]))
    x = inputs.to(device)
    y = labels.to(device)
    loss_fn = b2.CrossEntropyLoss(session)
    a = layer.down.detach().cpu().clone().requires_grad_()
    b = layer.up.detach().cpu().clone().requires_grad_()
    target = torch.optim.SGD((a, b), lr=.8, momentum=.1)
    trial = torch.optim.SGD(layer.parameters(), lr=.8, momentum=.1)
    losses = []
    for _ in range(steps):
        target.zero_grad(set_to_none=True)
        trial.zero_grad(set_to_none=True)
        reference = F.cross_entropy(.5 * F.linear(F.linear(inputs, a), b), labels)
        value = loss_fn(layer(x), y)
        torch.testing.assert_close(value.cpu(), reference, atol=2e-6, rtol=2e-6)
        losses.append(float(value.detach().cpu()))
        value.backward()
        reference.backward()
        assert layer.weight.grad is None
        assert layer.down.grad is not None and layer.up.grad is not None
        torch.testing.assert_close(layer.down.grad.cpu(), a.grad, atol=2e-6, rtol=3e-6)
        torch.testing.assert_close(layer.up.grad.cpu(), b.grad, atol=2e-6, rtol=3e-6)
        trial.step()
        target.step()
    assert not layer.weight.detach().cpu().count_nonzero()
    merged = layer.export_linear().cpu()
    torch.testing.assert_close(merged(inputs), .5 * F.linear(F.linear(inputs, a), b),
                               atol=2e-6, rtol=3e-6)
    assert losses[-1] < losses[0]
    return {"losses": losses, "run": session.stats(), "optimizer": "torch.optim.SGD"}


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as backend:
            print(json.dumps(train(backend, "aigpu:1", steps=3)), flush=True)
