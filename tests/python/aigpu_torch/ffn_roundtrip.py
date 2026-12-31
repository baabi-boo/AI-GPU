# SPDX-License-Identifier: Apache-2.0
"""Compare a full native feed-forward job to eager PyTorch on CPU."""

from __future__ import annotations

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.feedforward import FeedForward
from aigpu_torch.kernels import Session


def operands(width=5, hidden=7, out=4, leading=(2, 3)):
    def rand(*shape):
        return (torch.randn(*shape) * .3).requires_grad_()

    return dict(input=rand(*leading, width), gate=rand(hidden, width), up=rand(hidden, width),
                down=rand(out, hidden), gain=rand(width), offset=rand(width), gate_bias=rand(hidden),
                up_bias=rand(hidden), down_bias=rand(out), residual=rand(*leading, out),
                channel=rand(out), enabled=torch.rand(leading) < .8,
                hidden_keep=torch.rand(*leading, hidden) < .75, output_keep=torch.rand(*leading, out) < .5)


def reference(spec, input, gate, down, up=None, *, gain=None, offset=None, gate_bias=None, up_bias=None,
              down_bias=None, residual=None, channel=None, hidden_keep=None, output_keep=None, enabled=None):
    values = input
    if spec.normalization == "rms":
        values = F.rms_norm(values, (input.size(-1),), eps=spec.epsilon)
    if spec.normalization == "layer":
        values = F.layer_norm(values, (input.size(-1),), eps=spec.epsilon)
    if gain is not None:
        values = values * (gain + int(spec.unit_offset))
    if offset is not None:
        values = values + offset
    branch = F.linear(values, gate, gate_bias)
    if spec.gate_limit:
        lo = None if spec.gate_max_only else -spec.gate_limit
        branch = branch.clamp(min=lo, max=spec.gate_limit)
    if spec.activation == "silu":
        branch = branch * (branch * (spec.silu_scale or 1.)).sigmoid()
    elif spec.activation == "relu":
        branch = branch.relu()
    elif spec.activation == "squared_relu":
        branch = branch.relu().square()
    elif spec.activation == "sigmoid":
        branch = branch.sigmoid()
    elif spec.activation in ("gelu", "gelu_tanh"):
        branch = F.gelu(branch, approximate="tanh" if spec.activation == "gelu_tanh" else "none")
    if up is not None:
        other = F.linear(values, up, up_bias)
        if spec.up_limit:
            other = other.clamp(-spec.up_limit, spec.up_limit)
        branch = branch * (other + spec.up_shift)
    if hidden_keep is not None:
        branch = branch * hidden_keep * (spec.hidden_multiplier or 1.)
    y = F.linear(branch, down, down_bias) * spec.alpha
    if channel is not None:
        y = y * channel
    if output_keep is not None:
        y = y * output_keep * (spec.output_multiplier or 1.)
    if residual is not None:
        y = y + residual * (spec.beta or 1.)
    return y if enabled is None else y * enabled.unsqueeze(-1)


def run(session):
    torch.manual_seed(432)
    spec = FeedForward(normalization="layer", unit_offset=True, checkpoint=True,
                       silu_scale=1.2, gate_limit=.75, gate_max_only=True,
                       up_limit=1.5, up_shift=1., hidden_multiplier=1.25, output_multiplier=2.,
                       alpha=.9, beta=-.25)
    source = operands(4, 5, 3, (3,))
    source["enabled"][:] = torch.tensor([1, 0, 1])
    data = {k: v.detach().to("aigpu:1").requires_grad_(v.requires_grad) for k, v in source.items()}
    expected = reference(spec, **source)
    actual = spec(session, **data)
    dy = torch.randn_like(expected)
    expected.backward(dy)
    actual.backward(dy.to("aigpu:1"))
    torch.testing.assert_close(actual.cpu(), expected, atol=3.e-6, rtol=1.e-4)
    errors = {}
    for key, value in source.items():
        if value.requires_grad:
            gradient = data[key].grad.cpu()
            torch.testing.assert_close(gradient, value.grad, atol=3.e-6, rtol=1.e-4, msg=key)
            errors[key] = float((gradient - value.grad).abs().max())
    if len(errors) != 11 or session.stats()["completed"] != 2:
        raise AssertionError("incomplete FFN job")
    return dict(gradients=errors, error=(actual.cpu() - expected).abs().max().item(), stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as current:
            print(json.dumps(run(current), allow_nan=False))
