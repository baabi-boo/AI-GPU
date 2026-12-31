# SPDX-License-Identifier: Apache-2.0
"""Evaluate native affine grid and masked warp, including shared-operand gradients."""

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision.grid import AffineGrid, GridSample


def exercise(session):
    torch.manual_seed(783)
    shape = (2, 3)
    x = torch.randn(2, 1, 3, 3, requires_grad=True)
    field = (torch.randn(2, 2, 3, 2) * .17).requires_grad_()
    matrix = torch.tensor([[1.1, -.12, .17], [.22, .81, .45]], requires_grad=True)
    fill = torch.tensor([.25], requires_grad=True)
    mask = torch.tensor([[[True, False, True], [True, True, False]],
                         [[False, True, True], [True, True, True]]])
    coordinates = AffineGrid(shape)(session, matrix, field=field)
    op = GridSample(shape, mode="linear", offset=True)
    sampled = op(session, x, field, matrix=matrix, fill=fill, enabled=mask)
    affine = F.affine_grid(matrix.double().expand(2, 2, 3), (2, 1, *shape), align_corners=False)
    grid = affine + field.double()
    shifted = x.double() - fill.double()[:, None, None]
    result = F.grid_sample(shifted, grid, mode="bilinear", align_corners=False)
    target = (result + fill.double()[:, None, None]) * mask[:, None]
    incoming = torch.randn_like(coordinates), torch.randn_like(sampled)
    leaves = dict(x=x, field=field, matrix=matrix, fill=fill)
    actual = torch.autograd.grad((coordinates, sampled), tuple(leaves.values()), incoming)
    reference = torch.autograd.grad((grid, target), tuple(leaves.values()), tuple(t.double() for t in incoming))
    errors = {}
    for key, observed, expected in zip(("grid", "sample", *leaves),
                                       (coordinates, sampled, *actual), (grid, target, *reference), strict=True):
        torch.testing.assert_close(observed, expected.float(), rtol=3.e-5, atol=3.e-6)
        errors[key] = float((observed.detach() - expected.detach().float()).abs().max())
    assert session.stats()["completed"] == 4 and session.stats()["pullbacks"] == 2
    return dict(errors=errors, stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register()
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(exercise(session), sort_keys=True), flush=True)
