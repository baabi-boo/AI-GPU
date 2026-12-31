# SPDX-License-Identifier: Apache-2.0
"""A differentiable PyTorch oracle for the combined B2 attention entry point."""

import json
import os

import torch

import aigpu_torch
from aigpu_torch.kernels.attention import Attention
from aigpu_torch.kernels.attention_layout import BlockMask, Rotation, ScorePlane, Sequence
from aigpu_torch.kernels.session import Session


def rotate(x, coefficients):
    cosine, sine = coefficients.unbind(-1)
    a, b = x.chunk(2, -1)
    return torch.cat((a * cosine - b * sine, b * cosine + a * sine), dim=-1)


def cpu_attention(q, k, v, bias, slopes, scales, scale, cap, *, table, visible, keep):
    # Queries are aligned to the last two keys. All rotary features use
    # split halves, and grouped heads share the sole KV head.
    query = rotate(q, table[1:])
    key = rotate(k, table)
    relative = torch.arange(3)[None, :] - torch.arange(1, 3)[:, None]
    score = scale * (query @ key.transpose(-2, -1)) * scales[:, None, None]
    score = score + slopes[:, None, None] * relative + bias[None, :, None, :]
    score = cap * (score / cap).tanh()
    score = score.masked_fill(~visible, -torch.inf)
    lse = score.logsumexp(-1)
    weights = score.softmax(-1)
    entropy = -(weights * score.log_softmax(-1).masked_fill(~visible, 0)).sum(-1)
    output = (weights * keep * 1.25) @ v
    return output, lse, entropy


def exercise(session, *, device="aigpu:1", partitions=2):
    torch.manual_seed(59)
    q, k, v, bias, slopes = [torch.randn(*shape) * .6 for shape in (
        (1, 2, 2, 4), (1, 1, 3, 4), (1, 1, 3, 2), (2, 3), (2,),
    )]
    host = [x.requires_grad_() for x in (q, k, v, bias, slopes, torch.tensor([.8, 1.2]),
                                         torch.tensor(.85), torch.tensor(1.6))]
    names = ("query", "key", "value", "bias", "slopes", "head_scales", "scale", "cap")
    trial = {n: x.detach().to(device, copy=True).requires_grad_()
             for n, x in zip(names, host, strict=True)}
    keep = torch.tensor([False, True, True])
    mask = torch.tensor([[True, True, True], [True, True, False]])
    blocks = BlockMask.from_rows(1, 1, ((0, 1, 2), (0, 2)))
    # The first row is causal, the second has both CSR and explicit masks.
    visible = torch.tensor([[True, True, False], [True, False, False]])
    rotation = Rotation(3, pairing="split_half")
    table = rotation.table(3, 4, base=1000)
    reference = cpu_attention(*host, table=table, visible=visible, keep=keep)
    seeds = tuple(torch.randn_like(v) for v in reference)
    torch.autograd.backward(reference, seeds)
    spec = Attention(partitions=partitions, left=1, right=0, sinks=1, logsumexp=True, entropy=True)
    settings = dict(trial)
    settings.update(
        bias=ScorePlane(trial["bias"], ("head",)),
        sequences=(Sequence.suffix(2, 3, start=3),),
        blocks=blocks,
        mask=mask.to(device),
        keep=keep.to(device),
        multiplier=1.25,
        rotation=rotation,
        rotary=table.to(device),
    )
    memory = spec.estimate(session, **settings)
    result = spec(session, **settings)
    outputs = (result.output, result.logsumexp, result.entropy)
    torch.autograd.backward(outputs, tuple(v.to(device) for v in seeds))

    def compare(actual, expected):
        first = actual.detach().cpu()
        second = expected.detach()
        torch.testing.assert_close(first, second, atol=5e-6, rtol=2e-5)
        return float((first - second).abs().max())

    assert session.calls()[-1].footprint == memory
    return {
        "run": session.stats(),
        "partitions": partitions,
        "errors": [compare(a, b) for a, b in zip(outputs, reference, strict=True)],
        "gradients": {key: compare(trial[key].grad, v.grad) for key, v in zip(names, host, strict=True)},
    }


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as backend:
            print(json.dumps(exercise(backend)), flush=True)
