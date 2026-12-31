# SPDX-License-Identifier: Apache-2.0
"""Compile two residual training steps and the resulting evaluation graph."""

from __future__ import annotations

import copy
from dataclasses import asdict
import json
import os

import torch
from torch import nn

from aigpu_cc import rv64
from aigpu_torch.fx import Backend


class Residual(nn.Module):
    def __init__(self):
        super().__init__()
        self.batch = nn.BatchNorm2d(2, momentum=.25)
        self.filter = nn.Conv2d(2, 2, 1, bias=False)
        self.group = nn.GroupNorm(1, 2)
        self.max = nn.MaxPool2d(2, stride=(2, 1))
        self.average = nn.AdaptiveAvgPool2d((1, 2))

    def forward(self, x):
        hidden = self.filter(self.batch(x))
        return self.average(self.max(x + self.group(hidden)))


def exercise(backend):
    torch.manual_seed(60)
    torch._dynamo.reset()
    model = Residual()
    expected = copy.deepcopy(model)
    compute = backend.compile(model)
    errors = {}
    start = len(backend.invocations)

    def check(name, result, reference):
        torch.testing.assert_close(result, reference, atol=2.e-5, rtol=1.e-4)
        gap = (result.detach().float() - reference.detach().float()).abs().max().item()
        errors[name] = max(gap, errors.get(name, 0.))

    for step in range(2):
        x = torch.randn(2, 2, 2, 3, requires_grad=True)
        copy_x = x.detach().clone().requires_grad_()
        y = compute(x)
        result = expected(copy_x)
        check("training", y, result)
        dy = torch.randn_like(result)
        y.backward(dy)
        result.backward(dy)
        check("input", x.grad, copy_x.grad)
        for name, param in model.named_parameters():
            opt = expected.get_parameter(name)
            check(name, param.grad, opt.grad)
            with torch.no_grad():
                for p in (param, opt):
                    p.add_(p.grad, alpha=-.01)
                    p.grad = None
        for name, buffer in model.named_buffers():
            check(name, buffer, expected.get_buffer(name))
        assert model.batch.num_batches_tracked.item() == step + 1
    model.eval()
    expected.eval()
    with torch.no_grad():
        fresh = torch.randn_like(x)
        check("evaluation", compute(fresh), expected(fresh))
        assert model.batch.num_batches_tracked.item() == 2
    runs = backend.invocations[start:]
    assert [item.phase for item in runs] == ["forward", "backward"] * 2 + ["inference"]
    assert runs[0].graph_digest == runs[2].graph_digest and runs[1].graph_digest == runs[3].graph_digest
    if backend.target == "simx-rv64":
        assert all(item.launches and item.instructions and item.result_digest for item in runs)
    return {"errors": errors, "runs": [asdict(r) for r in runs]}


if __name__ == "__main__":
    with Backend.simx(os.environ["AIGPU_FX_BUILD"], os.environ["AIGPU_FX_CACHE"],
                      runtime=os.environ.get("AIGPU_FX_RUNTIME"), options=rv64.Options(block=8)) as backend:
        print(json.dumps(exercise(backend), allow_nan=False), flush=True)
