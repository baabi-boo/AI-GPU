# SPDX-License-Identifier: Apache-2.0
"""Check gate order, directional masks and terminal derivatives against eager PyTorch."""

from __future__ import annotations

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.recurrent.native import Recurrence, Result


def operands(spec, *, batch=2, tokens=5, width=4, hidden=3, projection=0):
    d, g, p = spec.directions, spec.gates, projection or hidden

    def draw(*shape, base=0.):
        return (.35 * torch.randn(shape) + base).requires_grad_()

    args = dict(
        input=draw(batch, tokens, width), wi=draw(d, g, hidden, width), wh=draw(d, g, hidden, p),
        bi=draw(d, g, hidden), bh=draw(d, g, hidden),
        initial=draw(d, batch, p + (hidden if spec.has_cell else 0)),
        input_scale=draw(d, batch, width, base=1.), hidden_scale=draw(d, batch, p, base=1.),
        enabled=torch.rand(batch, tokens) < .85, reset=torch.rand(d, batch, tokens) < .15,
    )
    if spec.has_cell:
        args["peephole"] = draw(d, g - 1, hidden)
    if projection:
        args.update(projection=draw(d, p, hidden), projection_bias=draw(d, p))
    return args


def _clip(x, limit):
    if not limit:
        return x
    return torch.where(x.abs() >= limit, x.sign() * limit, x)


def reference(spec, input, wi, wh, *, bi=None, bh=None, initial=None, peephole=None,
              projection=None, projection_bias=None, input_scale=None, hidden_scale=None,
              enabled=None, reset=None):
    batch, time, _ = input.shape
    p, hidden = wh.shape[-1], wh.shape[-2]
    results, terminal = [], []
    for direction in range(spec.directions):
        reverse = spec.direction == "reverse" or direction == 1
        if initial is None:
            h = input.new_zeros(batch, p)
            c = input.new_zeros(batch, hidden)
        else:
            h = initial[direction, :, :p]
            c = initial[direction, :, p:] if spec.has_cell else None
        sequence = [None] * time
        for i in (reversed(range(time)) if reverse else range(time)):
            prev, old = h, c
            if reset is not None:
                clear = reset[direction, :, i, None].bool()
                h = torch.where(clear, 0., h)
                if spec.has_cell:
                    c = torch.where(clear, 0., c)
            x = input[:, i]
            if input_scale is not None:
                x = x * input_scale[direction]
            recurrent = h if hidden_scale is None else h * hidden_scale[direction]
            gates = []
            for j in range(spec.gates):
                left = F.linear(x, wi[direction, j], None if bi is None else bi[direction, j])
                transformed = recurrent
                if spec.cell == "gru_before" and j == 2:
                    transformed = recurrent * gates[0].sigmoid()
                right = F.linear(transformed, wh[direction, j], None if bh is None else bh[direction, j])
                if spec.cell == "gru" and j == 2:
                    right = right * gates[0].sigmoid()
                gates.append(left + right)
            if spec.cell == "tanh":
                h = gates[0].tanh()
            elif spec.cell == "relu":
                h = gates[0].relu()
            elif spec.cell in ("gru", "gru_before"):
                h = torch.lerp(gates[2].tanh(), h, gates[1].sigmoid())
            else:
                def tap(index, state):
                    return 0. if peephole is None else state * peephole[direction, index]

                forget = (gates[-3] + spec.forget_bias + tap(-2, c)).sigmoid()
                drive = (gates[0] + tap(0, c)).sigmoid() if spec.cell == "lstm" else 1. - forget
                c = _clip(forget * c + drive * gates[-2].tanh(), spec.cell_clip)
                h = c.tanh() * (gates[-1] + tap(-1, c)).sigmoid()
                if projection is not None:
                    bias = None if projection_bias is None else projection_bias[direction]
                    h = _clip(F.linear(h, projection[direction], bias), spec.projection_clip)
            if enabled is not None:
                active = enabled[:, i, None].bool()
                sequence[i] = torch.where(active, h, 0.)
                h = torch.where(active, h, prev)
                if spec.has_cell:
                    c = torch.where(active, c, old)
            else:
                sequence[i] = h
        results.append(torch.stack(sequence, dim=1))
        terminal.append(torch.cat((h, c), dim=-1) if spec.has_cell else h)
    return Result(torch.stack(results, dim=2), torch.stack(terminal) if spec.final else None)


def run(session):
    torch.manual_seed(88)
    spec = Recurrence("lstm", "both", forget_bias=.5, cell_clip=.9, projection_clip=.75, recompute=True)
    src = operands(spec, batch=1, tokens=3, width=2, hidden=2, projection=1)
    src["enabled"].fill_(True)
    src["reset"].zero_()
    src["reset"][1, 0, 0] = True
    actual = {k: v.detach().to("aigpu:1").requires_grad_(v.requires_grad) for k, v in src.items()}
    expected = reference(spec, **src)
    observed = spec(session, **actual)
    upstream = [torch.randn_like(t) for t in expected]
    torch.autograd.backward(expected, upstream)
    torch.autograd.backward(observed, [t.to("aigpu:1") for t in upstream])

    def distance(x, y):
        torch.testing.assert_close(x.cpu(), y, atol=3.e-6, rtol=1.e-4)
        return (x.detach().cpu() - y.detach()).abs().max().item()

    gradients = {key: distance(actual[key].grad, value.grad) for key, value in src.items()
                 if value.requires_grad}
    assert len(gradients) == 11 and session.stats()["completed"] == 2
    assert session.calls()[-1].footprint == spec.estimate(session, **actual)
    return dict(output=distance(observed.output, expected.output),
                final=distance(observed.final, expected.final), gradients=gradients, stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as active_session:
            print(json.dumps(run(active_session), allow_nan=False), flush=True)
