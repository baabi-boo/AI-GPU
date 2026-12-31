# SPDX-License-Identifier: Apache-2.0
"""Compare a weighted batch against a PyTorch log-softmax and CTC composition."""

import json
import os

import torch
from torch.nn import functional as F

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.speech import CTC, Transcript


def reference(spec, scores, transcript, lengths, *, weights=None, bias=None):
    x = scores.float()
    if spec.kind == "logits":
        x = x * spec.scale
        if bias is not None:
            x = x + bias.float()
        if spec.cap:
            x = spec.cap * (x / spec.cap).tanh()
        x = x.log_softmax(-1)
    loss = F.ctc_loss(x.transpose(0, 1), transcript.labels, lengths, transcript.lengths,
                      blank=spec.blank, reduction="none", zero_infinity=spec.zero_infinity)
    if weights is not None:
        loss = loss * weights
    if spec.reduction == "none":
        return loss
    if spec.reduction == "sum":
        return loss.sum()
    if spec.reduction == "mean":
        loss = loss / transcript.lengths.clamp_min(1)
    return loss.mean()


def run(session):
    torch.manual_seed(131)
    spec = CTC(blank=2, reduction="none", scale=1.25, cap=1.75, stride=3)
    inputs = dict(scores=torch.randn(2, 5, 4), weights=torch.tensor([1.5, .25]), bias=torch.randn(4))
    targets = Transcript.rows([[1, 1], [0, 3]])
    lengths = torch.tensor([5, 3])
    source = {k: v.requires_grad_() for k, v in inputs.items()}
    actual = {k: v.detach().to("aigpu:1").requires_grad_() for k, v in inputs.items()}
    expected = reference(spec, transcript=targets, lengths=lengths, **source)
    loss, posterior = spec.occupancy(session, targets=targets, input_lengths=lengths, **actual)
    upstream = torch.tensor([.8, -.6])
    expected.backward(upstream)
    loss.backward(upstream.to("aigpu:1"))
    normalized = ((source["scores"].detach() * spec.scale + source["bias"].detach())
                  / spec.cap).tanh().mul(spec.cap).log_softmax(-1).requires_grad_()
    unweighted = reference(CTC(blank=2, kind="projected", reduction="sum"), normalized, targets, lengths)
    occupancy = normalized.exp() - torch.autograd.grad(unweighted, normalized)[0]
    occupancy[1, 3:] = 0

    def error(a, b):
        lhs = a.detach().cpu()
        torch.testing.assert_close(lhs, b, rtol=5.e-5, atol=4.e-6)
        return (lhs - b.detach()).abs().max().item()

    gradients = {k: error(actual[k].grad, v.grad) for k, v in source.items()}
    assert not posterior.requires_grad
    assert session.stats()["completed"] == 2
    assert session.calls()[0].footprint == spec.estimate(
        session, targets=targets, input_lengths=lengths, **actual, gradients=(), posterior=True)
    assert session.calls()[1].footprint == spec.estimate(session, targets=targets, input_lengths=lengths, **actual)
    return dict(loss=error(loss, expected), posterior=error(posterior, occupancy),
                gradients=gradients, stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(run(session), allow_nan=False), flush=True)
