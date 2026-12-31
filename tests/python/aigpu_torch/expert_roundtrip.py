# SPDX-License-Identifier: Apache-2.0
"""Compare a differentiable routed classifier with an independent PyTorch graph."""

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels import CrossEntropy, ExpertMLP, Gate, Session


def parameters():
    return {k: (torch.randn(*shape) / 3).requires_grad_() for k, shape in (
        ("x", (2, 2, 4)), ("logits", (2, 2, 3)), ("gate", (3, 3, 4)), ("up", (3, 3, 4)),
        ("down", (3, 4, 3)), ("gate_bias", (3, 3)), ("up_bias", (3, 3)), ("down_bias", (3, 4)),
    )}


def reference(x, logits, gate, up, down, gate_bias, up_bias, down_bias, *,
              enabled=None, capacity=0, residual=None, clip=0., scale=1.):
    # Order the tokens explicitly. Gradients flow only through the selected
    # softmax probabilities, never through discrete sorting and admission.
    score, chosen = logits.flatten(0, -2).topk(2)
    mixing = score.softmax(dim=-1) * scale
    counts = [0] * gate.shape[0]
    rows = []
    for i, vector in enumerate(x.flatten(0, -2)):
        value = torch.zeros_like(vector) if residual is None else residual.flatten(0, -2)[i]
        if enabled is None or bool(enabled.flatten()[i]):
            for j, index in enumerate(chosen[i].tolist()):
                if capacity and counts[index] == capacity:
                    continue
                counts[index] += 1
                a = F.linear(vector, gate[index], gate_bias[index])
                b = F.linear(vector, up[index], up_bias[index])
                if clip:
                    a = a.clamp(-clip, clip)
                    b = b.clamp(-clip, clip)
                y = F.linear(F.silu(a) * b, down[index], down_bias[index])
                value = value + mixing[i, j] * y
        rows.append(value)
    return torch.stack(rows).reshape(x.shape)


def compare(actual, expected):
    first = actual.detach().cpu()
    second = expected.detach().cpu()
    torch.testing.assert_close(first, second, atol=4e-6, rtol=2e-5)
    return float((first - second).abs().max())


def exercise(session, device="aigpu:1"):
    torch.manual_seed(187)
    host = parameters()
    host["mass"] = torch.rand(2, 2, 4).add_(.5).requires_grad_()
    trial = {k: v.detach().to(device, copy=True).requires_grad_() for k, v in host.items()}
    mask = torch.tensor([[True, False], [True, True]])
    expected = reference(**{k: v for k, v in host.items() if k != "mass"},
                         enabled=mask, capacity=1, residual=host["x"], clip=.6, scale=.8)
    target = host["mass"] / host["mass"].sum(-1, keepdim=True)
    scores = 2 * torch.tanh(expected / 2)
    entropy = -((.9 * target + .025) * scores.log_softmax(-1)).sum(-1)
    objective = (entropy + .03 * scores.logsumexp(-1).square()).mean()
    (objective * 1.25).backward()

    policy = Gate(3, 2, capacity=1, scale=.8)
    layer = ExpertMLP(policy, clip=.6)
    operands = {k: v for k, v in trial.items() if k != "mass"}
    staged = mask.to(device)
    memory = layer.estimate(session, **operands, enabled=staged, residual=trial["x"])
    routed = layer.route(session, **operands, enabled=staged, residual=trial["x"])
    torch.testing.assert_close(routed.dispatch.enabled, mask)
    assert routed.dispatch.accepted + routed.dispatch.dropped == 6
    assert (routed.dispatch.utilization(policy) <= 1).all()
    criterion = CrossEntropy(smoothing=.1, z_loss=.03, cap=2.)
    result = criterion.classify(session, routed.output, trial["mass"], probabilities=True)
    (result.loss * 1.25).backward()
    assert memory == session.calls()[-1].footprint
    return {
        "run": session.stats(),
        "output_error": compare(routed.output, expected),
        "loss_error": compare(result.loss, objective),
        "probability_error": compare(result.probabilities, scores.softmax(-1)),
        "gradients": {k: compare(trial[k].grad, v.grad) for k, v in host.items()},
        "accepted": routed.dispatch.accepted,
        "dropped": routed.dispatch.dropped,
    }


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as backend:
            print(json.dumps(exercise(backend)), flush=True)
