# SPDX-License-Identifier: Apache-2.0
"""Compare native Fourier and overlap-add derivatives with torch.fft."""

import json
import os

import torch
from torch.nn import functional as F

import aigpu_torch
from aigpu_torch.audio import STFT
from aigpu_torch.kernels import Session


def taps(spec, coefficients):
    if coefficients is not None:
        w = coefficients
    elif spec.mode == "rectangular":
        w = torch.ones(spec.window, dtype=torch.float64)
    elif spec.mode == "blackman_harris":
        k = torch.arange(spec.window, dtype=torch.float64)
        x = (2. * torch.pi / (spec.window - int(spec.symmetric))) * k
        w = .35875 - .48829 * x.cos() + .14128 * (2. * x).cos() - .01168 * (3. * x).cos()
    else:
        w = getattr(torch, spec.mode + "_window")(spec.window, periodic=not spec.symmetric, dtype=torch.float64)
    n = spec.fft - spec.window
    return F.pad(w, (n // 2, n - n // 2))


def oracle(spec, signal, coefficients=None):
    t = spec.frames(signal.shape[1])
    if spec.preemphasis:
        signal = signal - F.pad(signal[:, :-1], (1, 0)) * spec.preemphasis
    end = spec.fft + spec.hop * (t - 1)
    idx = torch.arange(end) - spec.border
    size = signal.shape[1]
    if spec.padding == "zero":
        x = signal[:, idx.clamp(0, size - 1)] * ((idx >= 0) & (idx < size))
    elif spec.padding == "border" or size == 1:
        x = signal[:, idx.clamp(0, size - 1)]
    elif spec.padding == "circular":
        x = signal[:, idx % size]
    else:
        m = idx % ((size - 1) * 2)
        x = signal[:, size - 1 - (m - (size - 1)).abs()]
    blocks = x.unfold(1, spec.fft, spec.hop) * taps(spec, coefficients)
    fft = torch.fft.rfft if spec.one_sided else torch.fft.fft
    return torch.view_as_real(fft(blocks, norm="ortho" if spec.unitary else "backward"))


def synthesis(spec, spectrum, size, coefficients=None, minimum=0.):
    h = torch.view_as_complex(spectrum.contiguous())
    fn = torch.fft.irfft if spec.one_sided else torch.fft.ifft
    frames = fn(h, n=spec.fft, norm="ortho" if spec.unitary else "backward").real
    window = taps(spec, coefficients)
    loc = torch.arange(spec.fft)[None] + torch.arange(frames.shape[1])[:, None] * spec.hop
    idx = loc - spec.border
    valid = (idx >= 0) & (idx < size)
    dst = idx.clamp(0, size - 1).flatten()
    env = frames.new_zeros(size).index_add(0, dst, (window.square() * valid).flatten())
    raw = frames.new_zeros(frames.shape[0], size).index_add(1, dst, (frames * window * valid).flatten(1))
    signal = raw / torch.where(env > minimum, env, 1.)
    tail = []
    prev = 0.
    for i in range(size):
        prev = torch.where(env[i] > minimum, signal[:, i] + spec.preemphasis * prev, 0.)
        tail.append(prev)
    return torch.stack(tail, dim=1), env.expand_as(signal)


def run(session):
    torch.manual_seed(1092)
    spec = STFT(5, 2, mode="custom", padding="reflect", preemphasis=.25, unitary=True)
    x = torch.randn(1, 7, dtype=torch.float32).double().requires_grad_()
    w = torch.rand(5).add(.5).double().requires_grad_()
    mask = torch.rand(1, 4, 3, 2).double()
    expected = oracle(spec, x, w)
    y, envelope = synthesis(spec, expected * mask, 7, w)
    upstream = torch.randn_like(y)
    y.backward(upstream)
    actual = x.detach().to("aigpu:1", torch.float32).requires_grad_()
    window = w.detach().to("aigpu:1", torch.float32).requires_grad_()
    frequencies = spec(session, actual, coefficients=window)
    z, env = spec.inverse(session, frequencies * mask.to("aigpu:1", torch.float32), 7,
                          coefficients=window, envelope=True)
    z.backward(upstream.to("aigpu:1", torch.float32))

    def distance(a, b):
        observed = a.detach().cpu().double()
        torch.testing.assert_close(observed, b, atol=3.e-6, rtol=2.e-5)
        return (observed - b.detach()).abs().max().item()

    assert not env.requires_grad
    assert session.stats()["completed"] == 4
    assert session.calls()[-1].footprint == spec.estimate(session, actual, coefficients=window)
    return dict(spectrum=distance(frequencies, expected), signal=distance(z, y), envelope=distance(env, envelope),
                input_gradient=distance(actual.grad, x.grad), tap_gradient=distance(window.grad, w.grad),
                stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(run(session), allow_nan=False), flush=True)
