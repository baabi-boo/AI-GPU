# SPDX-License-Identifier: Apache-2.0
"""Compare a grouped encoder and its tied transposed decoder against PyTorch."""

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision import Convolution


def sample(*shape):
    return (torch.randn(*shape) * .3).requires_grad_()


def exercise(session):
    torch.manual_seed(9283)
    image = sample(1, 2, 4, 5)
    weight = sample(4, 1, 2, 3)
    bias = sample(4)
    gain = sample(4)
    residual = sample(1, 4, 2, 3)
    enabled = torch.tensor([[[True, True, False], [True, False, True]]])
    direct = Convolution(padding=((0, 0), (1, 1)), stride=2, groups=2, activation="silu",
                         algorithm="lowered", alpha=.7, beta=-.25)
    reverse = Convolution(padding=(0, 1), stride=2, groups=2, transpose=True,
                          algorithm="indexed", activation="gelu_tanh")
    options = dict(gain=gain, residual=residual, enabled=enabled)
    hidden = direct(session, image, weight, bias, **options)
    output = reverse(session, hidden, weight, output_size=image.shape)
    features = F.conv2d(image.double(), weight.double(), stride=2, padding=(0, 1), groups=2)
    encoded = F.silu(features * direct.alpha + bias.double()[:, None, None])
    encoded = (encoded * gain.double()[:, None, None] + residual.double() * direct.beta) * enabled[:, None]
    decoded = F.conv_transpose2d(encoded, weight.double(), stride=2, padding=(0, 1), groups=2)
    target = F.gelu(decoded, approximate="tanh")
    seed = torch.randn_like(output)
    inputs = dict(image=image, weight=weight, bias=bias, gain=gain, residual=residual)
    actual = torch.autograd.grad(output, tuple(inputs.values()), seed)
    expected = torch.autograd.grad(target, tuple(inputs.values()), seed.double())
    errors = {}
    for key, left, right in zip(("hidden", "output", *inputs), (hidden, output, *actual),
                                (encoded, target, *expected), strict=True):
        reference = right.detach().float()
        torch.testing.assert_close(left, reference, rtol=3.e-5, atol=3.e-6)
        errors[key] = float((left.detach() - reference).abs().max())
    assert session.calls()[-1].footprint == direct.estimate(session, image, weight, bias, **options)
    assert session.stats()["completed"] == 4 and session.stats()["pullbacks"] == 2
    return dict(errors=errors, stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register()
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(exercise(session), sort_keys=True), flush=True)
