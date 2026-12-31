# SPDX-License-Identifier: Apache-2.0
"""Compare native spectral features and derivatives to a dense PyTorch oracle."""

import json
import math
import os

import torch
from torch.nn import functional as F

import aigpu_torch
from aigpu_torch.audio.mel import Mel
from aigpu_torch.kernels import Session


def delta(x, radius):
    n = x.shape[0]
    i = torch.arange(n)
    total = 0.
    scale = 0.
    for k in range(1, radius + 1):
        total = total + k * (x[(i + k).clamp_max(n - 1)] - x[(i - k).clamp_min(0)])
        scale += 2 * k * k
    return total / scale


def reference(spec, x, filters, lengths=None):
    x = x.double()
    if x.ndim == 4:
        x = x.norm(dim=-1)
    energy = F.linear(x.pow(spec.power), filters.double())
    outputs = []
    for i, row in enumerate(energy):
        n = row.shape[0] if lengths is None else int(lengths[i])
        if n == 0:
            outputs.append(row.new_zeros(row.shape[0], spec.order + 1, spec.channels))
            continue
        y = row[:n]
        if spec.compression == "log1p":
            y = y.log1p()
        elif spec.compression != "identity":
            clipped = torch.where(y > spec.minimum, y, spec.minimum)
            y = clipped.log() if spec.compression == "log" else clipped.log10()
            if spec.compression == "decibel":
                y = y * (20. / spec.power)
        if spec.top:
            cutoff = y.amax() - spec.top
            y = torch.where(y < cutoff, cutoff, y)
        y = y * spec.gain + spec.bias
        if spec.cepstra:
            cols = torch.arange(spec.bands, dtype=torch.float64)
            rows = torch.arange(spec.cepstra, dtype=torch.float64)
            bases = torch.cos(torch.pi * (cols + .5) * rows[:, None] / spec.bands)
            scales = torch.full_like(rows, 2.)
            if spec.ortho:
                scales = torch.where(rows == 0., 1., 2.).double().div(spec.bands).sqrt()
            if spec.lifter:
                scales *= 1. + spec.lifter / 2. * torch.sin(torch.pi * (rows + 1.) / spec.lifter)
            y = F.linear(y, scales[:, None] * bases)
        components = [y]
        for j in range(spec.order):
            components.append(delta(components[-1], spec.radius))
        outputs.append(F.pad(torch.stack(components, dim=1), (0, 0, 0, 0, 0, row.shape[0] - n)))
    return torch.stack(outputs).float()


def bank(spec):
    def forward(x):
        if spec.scale == "htk":
            return torch.log1p(x / 700.)
        if spec.scale == "slaney":
            return x * .015 if x <= 1000 else 15. + torch.log(x / 1000.) * (27. / math.log(6.4))
        return x

    def inverse(y):
        if spec.scale == "htk":
            return 700. * torch.expm1(y)
        if spec.scale == "slaney":
            return torch.where(y <= 15., y / .015, 1000. * torch.exp((y - 15.) * (math.log(6.4) / 27.)))
        return y

    a, b = torch.tensor([spec.low, spec.high], dtype=torch.float64)
    grid = inverse(torch.linspace(forward(a), forward(b), spec.bands + 2, dtype=torch.float64))
    f = torch.arange(spec.bins, dtype=torch.float64) * (spec.sample_rate / spec.fft)
    lhs, center, rhs = grid[:-2, None], grid[1:-1, None], grid[2:, None]
    triangle = torch.minimum((f - lhs) / (center - lhs), (rhs - f) / (rhs - center)).clamp_min(0.)
    return triangle * 2. / (rhs - lhs) if spec.area else triangle


def run(session):
    torch.manual_seed(44)
    x = torch.randn(1, 4, 4, 2, requires_grad=True)
    filters = torch.rand(3, 4, requires_grad=True)
    spec = Mel(7, 3, scale="custom", compression="decibel", power=1.5, cepstra=2,
               order=2, radius=1, lifter=9., top=3.)
    expected = reference(spec, x, filters)
    device = x.detach().to("aigpu:1").requires_grad_()
    w = filters.detach().to("aigpu:1").requires_grad_()
    result, weights = spec(session, device, filters=w, return_bank=True)
    upstream = torch.randn_like(expected)
    expected.backward(upstream)
    result.backward(upstream.to("aigpu:1"))
    assert not weights.requires_grad and session.stats()["completed"] == 2
    assert session.calls()[1].footprint == spec.estimate(session, device, filters=w)

    def difference(a, b):
        torch.testing.assert_close(a.cpu(), b, atol=6.e-6, rtol=3.e-5)
        return (a.detach().cpu() - b.detach()).abs().max().item()

    return dict(values=difference(result, expected), weights=difference(weights, filters),
                input_gradient=difference(device.grad, x.grad), filter_gradient=difference(w.grad, filters.grad),
                stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(run(session), allow_nan=False), flush=True)
