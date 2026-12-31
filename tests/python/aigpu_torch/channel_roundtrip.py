# SPDX-License-Identifier: Apache-2.0
"""Compare fused masked channel training and running state to a host FP64 oracle."""

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.channel import ChannelNorm, ChannelNormNd
from aigpu_torch.kernels import Session


def exercise(session, device="aigpu:0"):
    torch.manual_seed(5439)
    layer = ChannelNormNd(session, 3, ChannelNorm("batch", activation="silu", partitions=2),
                          momentum=.25, track_running_stats=True, device=device)
    mask = torch.tensor([[True, False, True, True], [False, True, True, False]])
    inputs = torch.randn(2, 3, 4)
    add = torch.randn_like(inputs) * .3
    x = inputs.to(device=device).requires_grad_()
    residual = add.to(device=device).requires_grad_()
    result = layer.analyze(x, residual=residual, enabled=mask.to(device))
    train = result.output
    layer.eval()
    evaluated = layer(train)
    seed = torch.randn_like(inputs)
    evaluated.backward(seed.to(device))
    a = inputs.double().requires_grad_()
    r = add.double().requires_grad_()
    weight = torch.ones(3, dtype=torch.float64, requires_grad=True)
    bias = torch.zeros_like(weight, requires_grad=True)
    valid = a.transpose(1, 2)[mask]
    variance, mean = torch.var_mean(valid, dim=0, correction=0)
    inverse = torch.rsqrt(variance + layer.spec.eps)
    normalized = (a - mean[:, None]) * inverse[:, None]
    first = F.silu(normalized * weight[:, None] + bias[:, None] + r) * mask[:, None]
    pop_mean = mean.detach() * .25
    pop_var = .75 + .25 * valid.detach().var(0)
    y = (first - pop_mean[:, None]) * torch.rsqrt(pop_var[:, None] + layer.spec.eps)
    final = F.silu(y * weight[:, None] + bias[:, None])
    final.backward(seed.double())
    errors = {}
    pairs = dict(
        train=(train, first), eval=(evaluated, final), x=(x.grad, a.grad),
        residual=(residual.grad, r.grad), weight=(layer.weight.grad, weight.grad),
        bias=(layer.bias.grad, bias.grad), mean=(result.statistics.mean, mean),
        inverse=(result.statistics.inverse_std, inverse), running_mean=(layer.running_mean, pop_mean),
        running_var=(layer.running_var, pop_var),
    )
    for name, (actual, expected) in pairs.items():
        actual = actual.detach().cpu()
        expected = expected.detach().float()
        torch.testing.assert_close(actual, expected, atol=2.e-6, rtol=2.e-5)
        errors[name] = (actual - expected).abs().max().item()
    assert layer.num_batches_tracked.item() == 1
    assert session.stats()["completed"] == 4 and session.stats()["pullbacks"] == 2
    return dict(errors=errors, stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register()
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(exercise(session), sort_keys=True), flush=True)
