# SPDX-License-Identifier: Apache-2.0
"""Check the fused energy recurrence against a full double-precision PyTorch tape."""

import json
import os

import torch

import aigpu_torch
from aigpu_torch.audio.pcen import Energy, PCEN
from aigpu_torch.kernels import Session


def oracle(spec, input, smoothing, strength, bias, exponent, epsilon, reference=None, lengths=None,
           reset=None, initial=None, trace=False):
    x = input.double()
    batch, frames, channels = x.shape
    s, a, b, p, eps = (value.double() for value in (smoothing, strength, bias, exponent, epsilon))
    ref = x if reference is None else reference.double()
    seed = x.new_zeros((batch, channels)) if initial is None else initial.double()
    state = seed
    outputs, history = [], []
    for i in range(frames):
        valid = (lengths > i)[:, None] if lengths is not None else torch.ones(batch, 1, dtype=torch.bool)
        start = torch.full((batch, 1), i == 0, dtype=torch.bool)
        if reset is not None:
            start = start | reset[:, i, None].bool()
        old = torch.where(start, seed, state)
        level = torch.stack([ref[:, i, max(0, j - spec.radius):j + spec.radius + 1].max(dim=1).values
                             for j in range(channels)], dim=1)
        candidate = old + s * (level - old)
        if spec.prime:
            candidate = torch.where(start, level, candidate)
        state = torch.where(valid, candidate, state)
        z = x[:, i] * (eps + state).pow(-a)
        value = (z + b).pow(p) - b.pow(p)
        outputs.append(torch.where(valid, value, 0.))
        history.append(torch.where(valid, state.detach(), 0.))
    report = torch.stack(history, dim=1).float() if trace else None
    return Energy(torch.stack(outputs, dim=1).float(), state.float(), report)


def example(batch=2, frames=3, channels=3):
    def sample(*shape):
        return (.1 + .8 * torch.rand(shape)).requires_grad_()
    return dict(input=sample(batch, frames, channels), smoothing=sample(), exponent=sample(channels),
                strength=sample(channels), epsilon=sample(), bias=sample(),
                initial=sample(batch, channels), reference=sample(batch, frames, channels))


def run(session):
    torch.manual_seed(113)
    spec = PCEN(radius=1, stride=2)
    args = example()
    controls = dict(lengths=torch.tensor([3, 1]), reset=torch.tensor([[0, 0, 1], [0, 0, 0]]), trace=True)
    expected = oracle(spec, **args, **controls)
    device = {k: v.detach().to("aigpu:1").requires_grad_() for k, v in args.items()}
    actual = spec(session, **device, **controls)
    seeds = tuple(torch.randn_like(v) for v in expected[:2])
    torch.autograd.backward(expected[:2], seeds)
    torch.autograd.backward(actual[:2], tuple(x.to("aigpu:1") for x in seeds))
    assert not actual.trace.requires_grad and session.stats()["completed"] == 2
    assert session.calls()[0].footprint == spec.estimate(session, **device, **controls, gradients=())
    assert session.calls()[1].footprint == spec.estimate(session, **device, **controls)

    def difference(a, b):
        torch.testing.assert_close(a.cpu(), b, atol=5.e-6, rtol=3.e-5)
        return (a.detach().cpu() - b.detach()).abs().max().item()

    return dict(outputs=[difference(a, b) for a, b in zip(actual, expected, strict=True)],
                gradients={k: difference(device[k].grad, v.grad) for k, v in args.items()}, stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(run(session), allow_nan=False), flush=True)
