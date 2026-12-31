# SPDX-License-Identifier: Apache-2.0
"""Compare native cross-attention including all sixteen input adjoints to eager CPU."""

from __future__ import annotations

import json
import math
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.cross.native import Attention
from aigpu_torch.kernels import Session


def operands(*, batch=2, shared=True, length=4, extent=5, width=4, channels=3, out=5,
             heads=4, groups=2, depth=3, values=2):
    def draw(*shape, base=0.):
        return (torch.randn(shape) * .3 + base).requires_grad_()

    return dict(
        input=draw(batch, length, width), memory=draw(1 if shared else batch, extent, channels),
        wq=draw(heads, depth, width), wk=draw(groups, depth, channels),
        wv=draw(groups, values, channels), wo=draw(out, heads, values), bq=draw(heads, depth),
        bk=draw(groups, depth), bv=draw(groups, values), bo=draw(out), input_gain=draw(width, base=1.),
        memory_gain=draw(channels, base=1.), head_scale=torch.rand(heads).add(.5).requires_grad_(),
        slope=draw(heads), residual=draw(batch, length, out), layer_scale=draw(out, base=.5),
        queries=torch.rand(batch, length) < .9, keys=torch.rand(batch, extent) < .85,
        visible=torch.rand(batch, length, extent) < .8, keep=torch.rand(batch, length, heads, extent) < .8,
    )


def reference(spec, input, memory, wq, wk, wv, wo, *, bq=None, bk=None, bv=None, bo=None,
              input_gain=None, memory_gain=None, head_scale=None, slope=None, residual=None,
              layer_scale=None, queries=None, keys=None, visible=None, keep=None):
    if spec.normalize_input:
        input = F.rms_norm(input, (input.shape[-1],), input_gain, spec.epsilon)
    if spec.normalize_memory:
        memory = F.rms_norm(memory, (memory.shape[-1],), memory_gain, spec.epsilon)
    n, length = input.shape[:2]
    extent = memory.shape[1]
    heads, depth = wq.shape[:2]

    def project(x, w, bias):
        y = F.linear(x, w.flatten(0, 1), None if bias is None else bias.flatten())
        y = y.unflatten(-1, w.shape[:2]).transpose(1, 2)
        return y.repeat_interleave(heads // w.shape[0], dim=1)

    q = project(input, wq, bq)
    k = project(memory, wk, bk)
    v = project(memory, wv, bv)
    scores = (q @ k.transpose(-1, -2)) * (spec.scale or 1. / math.sqrt(depth))
    delta = torch.arange(extent) - torch.arange(length)[:, None] - spec.offset
    if head_scale is not None:
        scores = scores * head_scale[:, None, None]
    if slope is not None:
        scores = scores + slope[:, None, None] * delta
    if spec.cap:
        scores = spec.cap * (scores / spec.cap).tanh()
    valid = torch.ones((n, 1, length, extent), dtype=torch.bool)
    if spec.left is not None:
        valid &= delta >= -spec.left
    if spec.right is not None:
        valid &= delta <= spec.right
    if keys is not None:
        valid &= keys[:, None, None, :].bool()
    if visible is not None:
        valid &= visible[:, None, :, :].bool()
    scores = scores.masked_fill(~valid, -torch.inf)
    adjusted = torch.where(valid.any(-1, keepdim=True), scores, 0.)
    weights = adjusted.softmax(-1) * valid
    if keep is not None:
        weights = weights * keep.transpose(1, 2) * (spec.multiplier or 1.)
    context = (weights @ v).transpose(1, 2).flatten(-2)
    result = F.linear(context, wo.flatten(1), bo)
    if layer_scale is not None:
        result = result * layer_scale
    if residual is not None:
        result = result + residual
    return result if queries is None else result * queries.unsqueeze(-1)


def run(session):
    torch.manual_seed(172)
    spec = Attention(shared=True, normalize_input=True, normalize_memory=True, cap=1.5,
                     left=2, right=0, offset=1, multiplier=1.25)
    source = operands(length=2, extent=3, width=3, channels=2, out=2, heads=2, groups=1, depth=2)
    source["queries"].fill_(True)
    source["keys"].fill_(True)
    source["visible"].fill_(True)
    source["visible"][1, 0] = False
    source["keep"][0, 1] = True
    data = {k: v.detach().to("aigpu:1").requires_grad_(v.requires_grad) for k, v in source.items()}
    expected = reference(spec, **source)
    projected = spec.estimate(session, **data)
    actual = spec(session, **data)
    incoming = torch.randn_like(expected)
    expected.backward(incoming)
    actual.backward(incoming.to("aigpu:1"))
    torch.testing.assert_close(actual.cpu(), expected, atol=3.e-6, rtol=1.e-4)
    errors = {}
    for key, value in source.items():
        if value.requires_grad:
            got = data[key].grad.cpu()
            torch.testing.assert_close(got, value.grad, atol=3.e-6, rtol=1.e-4, msg=key)
            errors[key] = (got - value.grad).abs().max().item()
    assert len(errors) == 16 and session.stats()["completed"] == 2
    assert session.calls()[-1].footprint == projected
    return dict(gradients=errors, error=(actual.cpu() - expected).abs().max().item(), stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as current:
            print(json.dumps(run(current), allow_nan=False), flush=True)
