# SPDX-License-Identifier: Apache-2.0
"""End-to-end adapted image classifier with training state and first derivatives."""

import json
import os

import torch
from torch import nn

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.models import prepare


def exercise(session, device="aigpu:0"):
    torch.manual_seed(413)
    reference = nn.Sequential(
        nn.Conv2d(1, 2, 1, bias=False),
        nn.BatchNorm2d(2, momentum=.25),
        nn.SiLU(),
        nn.Flatten(),
        nn.Linear(8, 3),
    )
    state = torch.get_rng_state()
    bundle = prepare(session, reference)
    assert torch.equal(state, torch.get_rng_state())
    assert len(bundle.plan.converted) == 4 and bundle.plan.retained[0].kind == "Flatten"
    model = bundle.model.to(device)
    values = torch.randn(2, 1, 2, 2)
    x = values.to(device).requires_grad_()
    y = values.double().requires_grad_()
    actual = model(x)
    expected = reference.double()(y)
    seed = torch.randn_like(actual, device="cpu")
    actual.backward(seed.to(device))
    expected.backward(seed.double())
    errors = {}

    def compare(key, got, want):
        got = got.detach().cpu().float()
        want = want.detach().cpu().float()
        torch.testing.assert_close(got, want, rtol=2.e-5, atol=3.e-6)
        errors[key] = (got - want).abs().max().item()

    compare("logits", actual, expected)
    compare("input", x.grad, y.grad)
    for name, param in model.named_parameters():
        compare(name, param.grad, reference.get_parameter(name).grad)
    for name, value in model.named_buffers():
        compare(name, value, reference.get_buffer(name))
    summary = session.stats()
    assert summary["completed"] == 8 and summary["pullbacks"] == 4
    return dict(plan=bundle.plan.as_record(), errors=errors, stats=summary)


if __name__ == "__main__":
    aigpu_torch.register()
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(exercise(session), sort_keys=True), flush=True)
