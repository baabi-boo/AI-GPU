# SPDX-License-Identifier: Apache-2.0
"""Check unpool and affine separable resampling on a shared B2 kernel session."""

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision.resize import Resize
from aigpu_torch.vision.unpool import Unpool


def exercise(session):
    torch.manual_seed(243)
    image = torch.randn(1, 2, 2, 3, requires_grad=True)
    fill = torch.tensor([.3, -.8], requires_grad=True)
    bias = torch.tensor([.12, .52], requires_grad=True)
    gain = torch.tensor([1.2, -.8], requires_grad=True)
    indices = torch.tensor([[[[0, 3, 3], [7, -1, 8]], [[1, 1, 2], [4, 7, 9]]]])
    enabled = torch.tensor([[[True, False, True], [True, True, False]]])
    scatter = Unpool((3, 4), "mean")
    upsample = Resize((2, 3), mode="linear", antialias=True)
    sparse = scatter(session, image, indices, fill=fill)
    y = upsample(session, sparse, gain=gain, bias=bias, enabled=enabled)

    points = indices.flatten(2)
    active = points >= 0
    zero = torch.zeros((1, 2, 12), dtype=torch.float64)
    count = zero.scatter_add(2, points.clamp_min(0), active.double())
    total = zero.scatter_add(2, points.clamp_min(0), image.double().flatten(2) * active)
    expected = torch.where(count > 0, total / count.clamp_min(1), fill.double()[None, :, None])
    expected = expected.reshape(1, 2, 3, 4)
    interpolated = F.interpolate(expected, (2, 3), mode="bilinear", align_corners=False, antialias=True)
    target = enabled[:, None] * (interpolated * gain.double()[:, None, None] + bias.double()[:, None, None])
    inputs = dict(image=image, fill=fill, gain=gain, bias=bias)
    seed = torch.randn_like(y)
    actual = torch.autograd.grad(y, tuple(inputs.values()), seed)
    reference = torch.autograd.grad(target, tuple(inputs.values()), seed.double())
    errors = {}
    for key, a, b in zip(("scatter", "output", *inputs), (sparse, y, *actual),
                         (expected, target, *reference), strict=True):
        torch.testing.assert_close(a, b.float(), atol=3.e-6, rtol=3.e-5)
        errors[key] = float((a.detach() - b.detach().float()).abs().max())
    assert session.stats()["completed"] == 4 and session.stats()["pullbacks"] == 2
    assert session.calls()[-1].footprint == scatter.estimate(session, image, indices, fill=fill)
    return dict(stats=session.stats(), errors=errors)


if __name__ == "__main__":
    aigpu_torch.register()
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(exercise(session), sort_keys=True), flush=True)
