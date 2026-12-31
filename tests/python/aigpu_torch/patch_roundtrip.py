# SPDX-License-Identifier: Apache-2.0
"""Compare weighted synthesis and pooling against independent torch primitives."""

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.vision import Patches, Pooling


def exercise(session):
    torch.manual_seed(5401)
    x = torch.randn(1, 2, 3, 4, requires_grad=True)
    weight = (.2 + torch.rand(2, 2, 2)).requires_grad_()
    temperature = torch.tensor([.5, 1.25], requires_grad=True)
    mask = torch.tensor([[[True, False, True], [True, True, False]]])
    patches = Patches.resolve((3, 4), 2, indexed=True, order="tokens")
    options = dict(weight=weight, enabled=mask)
    encoded = patches.extract(session, x, **options)
    decoded = patches.fold(session, encoded, **options, normalization="energy", epsilon=.125)
    pool = Pooling("softmax", 2, stride=1)
    result = pool(session, decoded, temperature=temperature)
    top = Pooling("max", output_size=(2, 2), return_indices=True)(session, result)

    raw = F.unfold(x.double(), 2)
    gain = weight.double().reshape(1, 8, 1) * mask.reshape(1, 1, -1)
    tokens = raw * gain
    folded = F.fold(tokens * gain, (3, 4), 2) / (F.fold(gain.square(), (3, 4), 2) + .125)
    windows = F.unfold(folded, 2).reshape(1, 2, 4, 2, 3)
    probs = (windows / temperature.double().reshape(1, 2, 1, 1, 1)).softmax(2)
    reduced = (windows * probs).sum(2)
    expected, winners = F.adaptive_max_pool2d(reduced, (2, 2), return_indices=True)
    torch.testing.assert_close(top.indices, winners)
    seed = torch.randn_like(top.values)
    operands = dict(x=x, weight=weight, temperature=temperature)
    observed = torch.autograd.grad(top.values, tuple(operands.values()), seed)
    target = torch.autograd.grad(expected, tuple(operands.values()), seed.double())
    errors = {}
    for key, left, right in zip(("columns", "fold", "pool", "top", *operands),
                                (encoded, decoded, result, top.values, *observed),
                                (tokens.transpose(1, 2), folded, reduced, expected, *target), strict=True):
        ref = right.detach().float()
        torch.testing.assert_close(left, ref, rtol=3.e-5, atol=3.e-6)
        errors[key] = float((left.detach() - ref).abs().max())
    assert session.stats()["completed"] == 8 and session.stats()["pullbacks"] == 4
    return dict(errors=errors, stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register()
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(exercise(session), sort_keys=True), flush=True)
