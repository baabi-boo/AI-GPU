# SPDX-License-Identifier: Apache-2.0
"""Independent dense PyTorch recurrences for checking host and RV64 jobs."""

from __future__ import annotations

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.sequence import Boundaries, Layout, Mixer, Result, State, Step


def controls(input, enabled, reset):
    shape = input.shape[:2]
    if enabled is None:
        enabled = torch.ones(shape, dtype=torch.bool)
    if reset is None:
        reset = torch.zeros(shape, dtype=torch.bool)
    return enabled.bool(), reset.bool()


def activate(x, name):
    if name == "identity":
        return x
    if name == "squared_relu":
        return x.relu().square()
    if name == "gelu_tanh":
        return F.gelu(x, approximate="tanh")
    if name == "sigmoid":
        return x.sigmoid()
    return getattr(F, name)(x)


def causal_reference(spec, input, filter, bias=None, *, initial=None, enabled=None, reset=None,
                     input_gate=None, gate=None, residual=None, final=False):
    batch, steps, channels = input.shape
    enabled, reset = controls(input, enabled, reset)
    length = (filter.shape[-1] - 1) * spec.dilation
    history = input.new_zeros((batch, channels, length)) if initial is None else initial
    drive = input if input_gate is None else input * activate(input_gate, spec.input_activation)
    result = []
    for t in range(steps):
        previous = history
        active = enabled[:, t, None]
        history = torch.where(reset[:, t, None, None], 0., history)
        x = torch.cat([history, drive[:, t, :, None]], dim=2)
        value = F.conv1d(x, filter, bias, dilation=spec.dilation, groups=spec.groups).squeeze(2)
        value = activate(value, spec.activation)
        if gate is not None:
            value = value * activate(gate[:, t], spec.gate_activation)
        if residual is not None:
            value = value + (spec.beta or 1.) * residual[:, t]
        result.append(torch.where(active, value, 0.))
        history = torch.where(active.unsqueeze(-1), x[:, :, 1:], previous)
    return Result(torch.stack(result, dim=1), history if final else None)


def scan_reference(spec, input, delta, a, b, c, *, skip=None, bias=None, gate=None, initial=None,
                   enabled=None, reset=None, final=False):
    batch, steps, channels = input.shape
    n = b.shape[-1]
    enabled, reset = controls(input, enabled, reset)
    state = input.new_zeros((batch, channels, n)) if initial is None else initial
    raw = delta + bias if bias is not None else delta
    dt = F.softplus(raw) if spec.softplus else raw
    if spec.minimum or spec.maximum:
        dt = dt.clamp(min=spec.minimum or None, max=spec.maximum or None)
    if (dt[enabled] < 0).any():
        raise ValueError("negative effective duration")
    dt = dt.repeat_interleave(channels // dt.shape[-1], dim=-1)
    a = -a.exp() if spec.log_a else a
    if a.ndim == 1:
        a = a[:, None]
    rate = a.repeat_interleave(channels // a.shape[0], dim=0)
    if spec.head_skip:
        skip = skip.repeat_interleave(channels // skip.numel())

    def at(x, step):
        return x if x.ndim == 2 else x[:, step].repeat_interleave(channels // x.shape[2], dim=1)

    result = []
    for t in range(steps):
        active = enabled[:, t, None]
        prev = torch.where(reset[:, t, None, None], 0., state)
        scale = dt[:, t, :, None]
        exponent = rate * scale
        if spec.exact_hold:
            zero = rate == 0
            divided = exponent.expm1() / torch.where(zero, 1., rate)
            scale = torch.where(zero, scale * (1. + .5 * exponent), divided)
        drive = at(b, t) * input[:, t, :, None]
        following = exponent.exp() * prev + scale * drive
        state = torch.where(active.unsqueeze(-1), following, state)
        output = (state * at(c, t)).sum(dim=-1)
        if skip is not None:
            output = output + skip * input[:, t]
        if gate is not None:
            output = output * F.silu(gate[:, t])
        result.append(torch.where(active, output, 0.))
    return Result(torch.stack(result, 1), state if final else None)


def mixer_reference(layer, input, boundaries, state, weights):
    layout = layer.layout
    masks = boundaries.operands()
    projected = F.linear(input, weights["in_proj.weight"], weights.get("in_proj.bias"))
    z, xbc, dt = projected.split([layout.channels, layout.features, layout.heads], dim=-1)
    conv = causal_reference(layer.filter.spec, xbc, weights["conv1d.weight"], weights.get("conv1d.bias"),
                            initial=state.history, final=layout.kernel > 1, **masks)
    x, b, c = conv.output.split([layout.channels, layout.coefficient, layout.coefficient], dim=-1)
    shape = (*input.shape[:2], layout.groups, layout.states)
    scan = scan_reference(layer.dynamics.spec, x, dt, weights["A_log"], b.reshape(shape), c.reshape(shape),
                          bias=weights["dt_bias"], skip=weights["D"], gate=z, initial=state.scan,
                          final=True, **masks)
    hidden = F.rms_norm(scan.output, (layout.channels,), weights["norm.weight"], layout.epsilon)
    y = F.linear(hidden, weights["out_proj.weight"], weights.get("out_proj.bias"))
    return Step(y * boundaries.enabled.unsqueeze(-1), State(scan.carry(), conv.final))


def run(session):
    torch.manual_seed(5218)
    device = "aigpu:1"
    layout = Layout(4, 6, 2, 3, kernel=3, bias=True, minimum=.01, maximum=1.)
    layer = Mixer(session, layout, checkpoint=2, device=device)
    weights = {k: v.requires_grad_() for k, v in layer.export_weights().items()}
    controls = Boundaries(torch.tensor([[True, False, True, True]]),
                          torch.tensor([[False, True, False, True]]))
    control_device = Boundaries(controls.enabled.to(device), controls.reset.to(device))

    def variable(*shape):
        return (.3 * torch.randn(*shape)).requires_grad_()

    x = variable(1, 4, layout.width)
    state = State(*(variable(*shape) for shape in layout.geometry.shapes(1)))
    expected = mixer_reference(layer, x, controls, state, weights)
    samples = [x, state.scan, state.history]
    converted = [v.detach().to(device).requires_grad_() for v in samples]
    actual = layer(converted[0], boundaries=control_device, state=State(*converted[1:]), final=True)
    targets = (expected.output, expected.state.scan, expected.state.history)
    outputs = (actual.output, actual.state.scan, actual.state.history)
    dy = tuple(torch.randn_like(y) for y in targets)
    torch.autograd.backward(targets, dy)
    torch.autograd.backward(outputs, tuple(g.to(device) for g in dy))

    def difference(result, reference):
        value = result.detach().cpu()
        other = reference.detach()
        torch.testing.assert_close(value, other, atol=1.e-5, rtol=2.e-5)
        return (value - other).abs().max().item()

    errors = [difference(output, target) for output, target in zip(outputs, targets, strict=True)]
    parameters = layer.parameters_by_key()
    gradients = {k: difference(parameters[k].grad, value.grad) for k, value in weights.items()}
    gradients.update({name: difference(a.grad, b.grad) for name, a, b in
                      zip(("input", "previous", "history"), converted, samples, strict=True)})
    stats = session.stats()
    if len(gradients) != 13 or stats["completed"] != 10:
        raise AssertionError("incomplete mixer pullback")
    return dict(outputs=errors, gradients=gradients, stats=stats)


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(run(session), allow_nan=False))
