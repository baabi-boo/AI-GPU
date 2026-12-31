# SPDX-License-Identifier: Apache-2.0
"""Check standard PyTorch layers with native ATen dispatch on host and RV64."""

import json
import os

import torch
from torch import nn

import aigpu_torch
from aigpu_torch.dispatch import Log, bind
from aigpu_torch.kernels import Session


def network():
    return nn.Sequential(
        nn.Conv2d(2, 2, 3, padding=1, groups=2),
        nn.SiLU(),
        nn.AvgPool2d(2),
        nn.ConvTranspose2d(2, 3, 2, stride=2, bias=False),
        nn.Upsample(size=(3, 4), mode="bilinear", align_corners=False),
    )


def exercise(session, device="aigpu:0"):
    torch.manual_seed(520)
    reference = network().double()
    model = network().to(device=device)
    model.load_state_dict(reference.state_dict())
    sample = torch.randn(1, 2, 4, 6)
    x = sample.to(device).requires_grad_()
    y = sample.double().requires_grad_()
    log = Log()
    with bind(session, device, log=log):
        actual = model(x)
    expected = reference(y)
    upstream = torch.randn_like(expected, dtype=torch.float32)
    actual.backward(upstream.to(device))
    expected.backward(upstream.double())
    errors = {}

    def compare(name, observed, target):
        cpu = observed.detach().cpu()
        target = target.detach().float()
        torch.testing.assert_close(cpu, target, atol=3.e-6, rtol=3.e-5)
        errors[name] = (cpu - target).abs().max().item()

    compare("image", actual, expected)
    compare("input", x.grad, y.grad)
    for name, param in model.named_parameters():
        compare(name, param.grad, reference.get_parameter(name).grad)
    assert [entry.op for entry in log.entries()] == [
        "convolution", "avg_pool2d", "convolution", "upsample_bilinear2d",
    ]
    assert session.stats()["completed"] == 8 and session.stats()["pullbacks"] == 4
    return dict(errors=errors, dispatch=log.stats(), stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register()
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(exercise(session), sort_keys=True), flush=True)
