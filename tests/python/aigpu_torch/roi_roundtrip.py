# SPDX-License-Identifier: Apache-2.0
"""Compare rotated grouped region alignment with PyTorch grid_sample in FP64."""

import json
import math
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision.roi import ROI


def golden(spec, x, boxes, offset=None, weight=None):
    """Bilinear oracle for fixed sample grids, zero or edge extension and aligned boxes."""
    assert spec.rank == 2 and all(spec.samples) and spec.aligned
    assert spec.boundary in ("replicate", "zeros") and not spec.position_sensitive
    ph, pw = spec.size
    sy, sx = spec.samples
    _, _, height, width = x.shape
    coords = [((torch.arange(n * k, dtype=x.dtype) + .5) / (n * k) - (.5 if spec.rotated else 0.))
              for n, k in zip((ph, pw), (sy, sx), strict=True)]
    v, u = torch.meshgrid(*coords, indexing="ij")
    result = []
    for region, box in enumerate(boxes.unbind()):
        batch = int(box[0].detach().item())
        x0 = box[1] * spec.scale[1] - .5
        y0 = box[2] * spec.scale[0] - .5
        w = (box[3] if spec.rotated else box[3] - box[1]) * spec.scale[1]
        h = (box[4] if spec.rotated else box[4] - box[2]) * spec.scale[0]
        parts = []
        for group, image in enumerate(x[batch:batch + 1].chunk(spec.groups, 1)):
            p, q = u, v
            if offset is not None:
                displacements = offset[region, group].repeat_interleave(sy, dim=1).repeat_interleave(sx, dim=2)
                p = p + displacements[0] * spec.offset_scale
                q = q + displacements[1] * spec.offset_scale
            a, b = p * w, q * h
            if spec.rotated:
                t = box[5] * (math.pi / 180 if spec.degrees else 1) * (-1 if spec.clockwise else 1)
                a, b = a * torch.cos(t) + b * torch.sin(t), b * torch.cos(t) - a * torch.sin(t)
            gx, gy = (2 * (x0 + a) + 1) / width - 1, (2 * (y0 + b) + 1) / height - 1
            grid = torch.stack((gx, gy), -1).unsqueeze(0)
            policy = "border" if spec.boundary == "replicate" else "zeros"
            samples = F.grid_sample(image, grid, align_corners=False, padding_mode=policy)
            bins = samples.reshape(-1, ph, sy, pw, sx)
            if spec.mode == "align_max":
                values = bins.permute(0, 1, 3, 2, 4).flatten(3).max(-1).values
            else:
                values = bins.mean((2, 4))
            if weight is not None:
                gain = weight[region, group]
                values = values * (torch.sigmoid(gain) if spec.sigmoid else gain)
            parts.append(values)
        result.append(torch.cat(parts))
    return torch.stack(result)


def exercise(session, device="aigpu:0"):
    torch.manual_seed(1423)
    spec = ROI((1, 2), samples=(2, 1), aligned=True, rotated=True, sigmoid=True,
               indexed=True, boundary="zeros", offset_scale=.1)
    values = dict(x=torch.randn(1, 2, 3, 4), boxes=torch.tensor([[0., 1.7, 1.65, 2.1, 2.3, -.37]]),
                  offset=torch.randn(1, 1, 2, 1, 2), weight=torch.randn(1, 1, 1, 2))
    native = {k: v.to(device).requires_grad_() for k, v in values.items()}
    cpu = {k: v.double().requires_grad_() for k, v in values.items()}
    actual = spec(session, **native)
    expected = golden(spec, **cpu)
    seed = torch.randn(expected.shape)
    actual.backward(seed.to(device))
    expected.backward(seed.double())
    errors = {}
    pairs = {k: (native[k].grad, cpu[k].grad) for k in values}
    pairs["output"] = actual, expected
    for name, (got, want) in pairs.items():
        a, b = got.detach().cpu(), want.detach().float()
        torch.testing.assert_close(a, b, atol=2.e-6, rtol=1.e-5)
        errors[name] = (a - b).abs().max().item()
    assert session.calls()[-1].footprint == spec.estimate(session, **native)
    assert session.stats()["completed"] == 2 and session.stats()["pullbacks"] == 1
    return dict(errors=errors, stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register()
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(exercise(session), sort_keys=True), flush=True)
