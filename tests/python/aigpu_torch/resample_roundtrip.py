# SPDX-License-Identifier: Apache-2.0
"""Rational sampling with an independently constructed sinc interpolation matrix."""

import json
import math
import os

import torch

import aigpu_torch
from aigpu_torch.audio.resample import Resample
from aigpu_torch.kernels import Session


def reference(spec, x, lengths=None, delays=None, rolloff=None, beta=None):
    x = x.double()
    if rolloff is None:
        rolloff = x.new_tensor(spec.rolloff)
    if beta is None:
        beta = x.new_tensor(spec.beta)
    bandwidth = rolloff.double() * min(1., spec.up / spec.down)
    t = spec.output_size(x.shape[2])
    coords = torch.arange(t, dtype=torch.float64) * spec.down / spec.up
    extra = math.ceil(spec.lobes / float(bandwidth.detach())) + 2
    results = []
    for row, data in enumerate(x):
        n = int(lengths[row]) if lengths is not None else data.shape[1]
        if n == 0:
            results.append(data.new_zeros(data.shape[0], t))
            continue
        points = torch.arange(-extra, data.shape[1] + extra)
        centers = coords if delays is None else coords + delays[row].double()
        distances = (points[None] - centers[:, None]) * bandwidth
        keep = distances.abs() < spec.lobes
        # Evaluate only interior taps so a square-root endpoint with
        # an excluded zero weight never receives an infinite pullback.
        d = torch.where(keep, distances, 0.)
        v = d / spec.lobes
        if spec.window == "kaiser":
            window = torch.special.i0(beta.double() * (1. - v.square()).sqrt()) / torch.special.i0(beta.double())
        else:
            h = (torch.pi * v / 2.).cos().square()
            window = h if spec.window == "hann" else h * (.36 + .64 * h)
        matrix = torch.where(keep, bandwidth * torch.sinc(d) * window, 0.)
        if spec.normalization == "normalize":
            matrix = matrix / matrix.sum(dim=1, keepdim=True)
        if spec.padding == "zero":
            matrix = matrix * ((points >= 0) & (points < n))
        if spec.normalization == "valid":
            valid = matrix.sum(dim=1, keepdim=True)
            matrix = matrix / torch.where(valid != 0., valid, 1.)
        if spec.padding == "reflect" and n > 1:
            idx = n - 1 - ((points % (2 * (n - 1))) - (n - 1)).abs()
        elif spec.padding == "circular":
            idx = points % n
        else:
            idx = points.clamp(0, n - 1)
        out = data[:, idx] @ matrix.T
        results.append(out * (torch.arange(t) < spec.output_size(n)))
    return torch.stack(results).float()


def run(session):
    torch.manual_seed(29)
    spec = Resample(6, 4, lobes=2, window="kaiser", normalization="normalize", padding="reflect")
    args = dict(x=torch.randn(1, 2, 7, requires_grad=True), delays=torch.tensor([.14], requires_grad=True),
                rolloff=torch.tensor(.825, requires_grad=True), beta=torch.tensor(4., requires_grad=True))
    dev = {k: x.detach().to("aigpu:1").requires_grad_() for k, x in args.items()}
    expected = reference(spec, **args)
    actual = spec(session, input=dev["x"], delays=dev["delays"], rolloff=dev["rolloff"], beta=dev["beta"])
    seed = torch.randn_like(expected)
    expected.backward(seed)
    actual.backward(seed.to("aigpu:1"))

    def difference(a, b):
        torch.testing.assert_close(a.cpu(), b, atol=7.e-6, rtol=3.e-5)
        return (a.detach().cpu() - b.detach()).abs().max().item()

    assert session.stats()["completed"] == 2
    assert session.calls()[-1].footprint == spec.estimate(session, dev["x"], delays=dev["delays"],
                                                         rolloff=dev["rolloff"], beta=dev["beta"])
    return dict(output=difference(actual, expected), stats=session.stats(),
                gradients={k: difference(dev[k].grad, x.grad) for k, x in args.items()})


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(run(session), allow_nan=False), flush=True)
