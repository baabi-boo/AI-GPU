# SPDX-License-Identifier: Apache-2.0
"""Compare native deformable convolution against a PyTorch FP64 sampler."""

import json
import os
from itertools import product
from math import prod

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision.deform import DeformConv


def golden(op, x, offset, weight, bias=None, mask=None, enabled=None):
    """Batched channel-first reference, pixel offsets and independent tap grids."""
    n, channels, *spatial = x.shape
    outputs, width, *kernel = weight.shape
    rank = len(kernel)
    target = tuple(offset.shape[-rank:])
    taps = prod(kernel)
    fields = 1 if op.shared else n
    positions = offset.reshape(fields, op.offset_groups, taps, rank, *target)
    gains = None
    if mask is not None:
        gains = mask.reshape(fields, op.offset_groups, taps, *target)
        if op.modulation == "sigmoid":
            gains = torch.sigmoid(gains)
        if op.modulation == "softmax":
            gains = torch.softmax(gains, dim=2)
    window = op.window(spatial, kernel)
    grids = torch.meshgrid(*(torch.arange(axis, dtype=x.dtype) for axis in target), indexing="ij")
    columns = []
    for tap, coords in enumerate(product(*(range(axis) for axis in kernel))):
        chunks = []
        for group, data in enumerate(x.chunk(op.offset_groups, dim=1)):
            points = []
            for axis, index in enumerate(coords):
                root = grids[axis] * window.stride[axis] - window.padding[axis][0]
                pos = root + index * window.dilation[axis] + (
                    positions[:, group, tap, axis] * op.offset_scale)
                points.append((2 * pos + 1) / spatial[axis] - 1)
            grid = torch.stack(points[::-1], dim=-1)
            if rank == 1:
                grid = torch.cat((grid, torch.zeros_like(grid)), -1).unsqueeze(1)
                data = data.unsqueeze(2)
            grid = grid.expand(n, *grid.shape[1:])
            sampled = F.grid_sample(data, grid, padding_mode="border" if op.boundary == "replicate"
                                    else "zeros", align_corners=False)
            if rank == 1:
                sampled = sampled.squeeze(2)
            if gains is not None:
                sampled = sampled * gains[:, group, tap].unsqueeze(1)
            chunks.append(sampled)
        columns.append(torch.cat(chunks, dim=1))
    values = torch.stack(columns, dim=2).reshape(n, op.groups, width, taps, -1)
    filters = weight.reshape(op.groups, outputs // op.groups, width, taps)
    result = torch.einsum("ngiks,goik->ngos", values, filters).reshape(n, outputs, *target)
    if bias is not None:
        result = result + bias.reshape(1, outputs, *([1] * rank))
    return result * enabled.unsqueeze(1) if enabled is not None else result


def exercise(session, device="aigpu:0"):
    torch.manual_seed(737)
    op = DeformConv(modulation="softmax", shared=True, offset_scale=.75,
                    indexed=True, lowered=True)
    values = dict(x=torch.randn(2, 2, 2, 3), offset=torch.randn(4, 2, 2) * .28,
                  mask=torch.randn(2, 2, 2), weight=torch.randn(2, 2, 1, 2), bias=torch.randn(2))
    enabled = torch.tensor([[[True, True], [False, True]], [[True, False], [True, True]]])
    native = {k: v.to(device).requires_grad_() for k, v in values.items()}
    cpu = {k: v.double().requires_grad_() for k, v in values.items()}
    actual = op(session, **native, enabled=enabled.to(device))
    expected = golden(op, **cpu, enabled=enabled)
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
    assert session.stats()["completed"] == 2 and session.stats()["pullbacks"] == 1
    return dict(errors=errors, stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register()
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(exercise(session), sort_keys=True), flush=True)
