# SPDX-License-Identifier: Apache-2.0
"""Direct PyTorch recurrence and independent host and SimX comparisons for delta memory."""

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.sequence import Delta, Result
from sequence_roundtrip import controls


def normalize(tensor, epsilon):
    return tensor * torch.rsqrt(tensor.square().sum(-1, keepdim=True) + epsilon)


def reference(spec, q, k, v, *, beta=None, decay=None, value_decay=None, gate=None,
              initial=None, log_a=None, dt_bias=None, enabled=None, reset=None, final=False):
    """Use the mathematical recurrence in FP64 without checkpointing or shared-head partials."""
    dtype = q.dtype
    b, t, h, width = v.shape
    g, dim = q.shape[-2:]
    enabled, reset = controls(q, enabled, reset)
    q = q.double().repeat_interleave(h // g, dim=2)
    k = k.double().repeat_interleave(h // g, dim=2)
    v = v.double()
    state = v.new_zeros((b, h, dim, width)) if initial is None else initial.double()
    if spec.normalize_q:
        q = normalize(q, spec.epsilon)
    if spec.normalize_k:
        k = normalize(k, spec.epsilon)
    q = q * (spec.scale or dim ** -.5)
    beta = v.new_ones((b, t, h)) if beta is None else beta.double()
    if spec.sigmoid_beta:
        beta = beta.sigmoid()
    if decay is None:
        decay = torch.zeros_like(beta)
    decay = decay.double()
    if decay.ndim == 3:
        decay = decay.unsqueeze(-1)
    if spec.softplus:
        offset = dt_bias.double() if dt_bias is not None else v.new_zeros(h)
        rate = log_a.double().exp() if log_a is not None else v.new_ones(h)
        decay = -rate[:, None] * F.softplus(decay + offset[:, None])
    retention = decay.unsqueeze(-1)
    if value_decay is not None:
        retention = retention + value_decay.double().unsqueeze(-2)
    if gate is not None:
        gate = gate.double()
        if spec.silu_gate:
            gate = F.silu(gate)

    outputs = []
    for i in range(t):
        active = enabled[:, i, None, None, None]
        prior = torch.where(reset[:, i, None, None, None], 0., state)
        prior = prior * retention[:, i].exp()
        innovation = v[:, i]
        if not spec.additive:
            innovation = innovation - (k[:, i, :, None, :] @ prior).squeeze(-2)
        correction = beta[:, i, :, None, None] * k[:, i, :, :, None] * innovation.unsqueeze(-2)
        state = torch.where(active, prior + correction, state)
        y = (q[:, i, :, None, :] @ state).squeeze(-2)
        if gate is not None:
            y = y * gate[:, i]
        outputs.append(torch.where(active.squeeze(-1), y, 0.))
    return Result(torch.stack(outputs, dim=1).to(dtype), state.float() if final else None)


def sample(*shape):
    return (torch.randn(*shape) * .4).requires_grad_()


def vectors(batch=2, tokens=6, groups=2, heads=4, keys=3, width=5):
    steps = batch, tokens, heads
    value = (*steps, width)
    return dict(q=sample(batch, tokens, groups, keys), k=sample(batch, tokens, groups, keys),
                v=sample(*value), initial=sample(batch, heads, keys, width),
                beta=sample(*steps), decay=sample(*steps, keys), log_a=sample(heads), dt_bias=sample(heads),
                value_decay=(-torch.rand(*value)).requires_grad_(), gate=sample(*value),
                enabled=torch.rand(batch, tokens) > .25, reset=torch.rand(batch, tokens) < .25)


def compare(actual, expected, leaves):
    torch.testing.assert_close(actual, expected, rtol=2.e-5, atol=2.e-5)
    incoming = tuple(torch.randn_like(v) for v in expected)
    observed = torch.autograd.grad(actual, leaves, incoming)
    target = torch.autograd.grad(expected, leaves, incoming)
    torch.testing.assert_close(observed, target, rtol=3.e-5, atol=3.e-5)
    return [float((a.detach() - b.detach()).abs().max())
            for a, b in zip((*actual, *observed), (*expected, *target), strict=True)]


def exercise(session):
    torch.manual_seed(156)
    args = vectors(1, 5, 1, 2, 3, 2)
    args["enabled"] = torch.tensor([[True, True, False, True, True]])
    args["reset"] = torch.tensor([[False, False, True, False, True]])
    op = Delta(normalize_q=True, normalize_k=True, sigmoid_beta=True,
               softplus=True, silu_gate=True, checkpoint=2)
    cost = op.estimate(session, **args, final=True)
    actual = op(session, **args, final=True)
    expected = reference(op, **args, final=True)
    labels = tuple(k for k, v in args.items() if v.requires_grad)
    leaves = tuple(args[k] for k in labels)
    first = compare((actual.output, actual.final), (expected.output, expected.final), leaves)
    assert cost == session.calls()[-1].footprint
    assert set(session.calls()[-1].gradients) == set(labels)
    return dict(errors=dict(zip(("output", "final", *labels), first, strict=True)), stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register()
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(exercise(session), sort_keys=True), flush=True)
