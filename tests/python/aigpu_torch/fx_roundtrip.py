# SPDX-License-Identifier: Apache-2.0
"""Compile a small classifier and attention step with checked native graphs."""

from __future__ import annotations

from dataclasses import asdict
import copy
import json
import os

import torch
import torch.nn.functional as F
from torch import nn

from aigpu_torch.fx import Backend


class Classifier(nn.Module):
    def __init__(self):
        super().__init__()
        self.block = nn.Sequential(nn.Linear(4, 6), nn.LayerNorm(6), nn.GELU(), nn.Linear(6, 3))

    def forward(self, x, labels):
        return F.cross_entropy(self.block(x), labels, ignore_index=-100)


class Attention(nn.Module):
    def forward(self, q, k, v):
        return F.scaled_dot_product_attention(q, k, v, is_causal=True)


def run(backend, model, args):
    torch._dynamo.reset()
    torch.manual_seed(642)
    oracle = copy.deepcopy(model)
    inputs = [t.detach().clone().requires_grad_(t.requires_grad) for t in args]
    reference = oracle(*inputs)
    actual = backend.compile(model)(*args)
    dy = torch.randn_like(reference)
    reference.backward(dy)
    actual.backward(dy)

    def error(x, y):
        torch.testing.assert_close(x, y, atol=2.e-5, rtol=1.e-4)
        return (x.detach() - y.detach()).abs().max().item()

    gradients = {}
    for i, (value, original) in enumerate(zip(args, inputs, strict=True)):
        if value.requires_grad:
            gradients[f"input{i}"] = error(value.grad, original.grad)
    for name, param in model.named_parameters():
        gradients[name] = error(param.grad, oracle.get_parameter(name).grad)
    records = backend.invocations[-2:]
    if tuple(r.phase for r in records) != ("forward", "backward"):
        raise AssertionError("expected compiled forward and backward invocations")
    if backend.target == "simx-rv64":
        for r in records:
            if not (r.launches and r.instructions and r.result_digest):
                raise AssertionError("missing native execution metrics")
    return dict(model=type(model).__name__, output=error(actual, reference), gradients=gradients,
                runs=[asdict(r) for r in records])


def exercise(backend):
    torch.manual_seed(71)
    x = torch.randn(3, 4, requires_grad=True)
    labels = torch.tensor([1, -100, 0])
    yield run(backend, Classifier(), (x, labels))
    features = tuple(torch.randn(1, 2, 3, 4, requires_grad=True) for _ in range(3))
    yield run(backend, Attention(), features)


if __name__ == "__main__":
    for reuse in (False, True):
        with Backend.simx(os.environ["AIGPU_FX_BUILD"], os.environ["AIGPU_FX_CACHE"],
                          runtime=os.environ.get("AIGPU_FX_RUNTIME"), require_cached=reuse) as session:
            for report in exercise(session):
                print(json.dumps(report, allow_nan=False))
            if len(session.compilations) != 4:
                raise AssertionError("unexpected graph count")
            if reuse and not all(c.cached for c in session.compilations):
                raise AssertionError("failed to recover a compiled graph from the native cache")
