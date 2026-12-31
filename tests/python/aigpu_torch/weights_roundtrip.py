# SPDX-License-Identifier: Apache-2.0
"""Compare retained packed weights and a trainable adapter with dense PyTorch."""

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.weights import Format, Image, Linear, Projection, cache_info, pack


def compare(actual, expected, leaves):
    torch.testing.assert_close(actual, expected, rtol=2e-5, atol=2e-5)
    upstream = torch.randn_like(actual)
    observed = torch.autograd.grad(actual, leaves, upstream)
    baseline = torch.autograd.grad(expected, leaves, upstream)
    torch.testing.assert_close(observed, baseline, rtol=2e-5, atol=2e-5)
    return [float((a.detach() - b.detach()).abs().max())
            for a, b in zip((actual, *observed), (expected, *baseline), strict=True)]


def exercise(session):
    torch.manual_seed(831)
    order = torch.randperm(13)
    importance = torch.rand(13)
    source = torch.randn(5, 13) * .35
    result = pack(session, source, Format("nf4", 4, 5, 1, 9, .4), order=order, importance=importance)
    image = Image.read(session, result.image.tensor())
    assert image == result.image
    dense = image.unpack(session)
    initial = cache_info(session)
    assert initial.images == 0

    def sample(*shape):
        return torch.randn(*shape, requires_grad=True)

    x = sample(2, 2, 13)
    b = sample(5)
    gate = sample(2, 2, 5)
    residual = sample(2, 2, 5)
    enabled = torch.tensor([[1, 0], [1, 1]], dtype=torch.uint8)
    mask = enabled.bool().unsqueeze(-1)
    with image.load(session) as weight:
        options = dict(gate=gate, residual=residual, enabled=enabled)
        project = Projection(activation="silu", alpha=1.25, beta=-.5, partitions=2)
        cost = project.estimate(weight, x, b, **options)
        actual = project(weight, x, b, **options)
        value = F.silu(1.25 * F.linear(x, dense) + b) * gate - .5 * residual
        errors = compare(actual, torch.where(mask, value, 0.), (x, b, gate, residual))
        assert cost == session.calls()[-1].footprint
        rounded = Projection(input_type="bf16", weight_type="fp16", precast=True)
        target = F.linear(x.bfloat16().float(), dense.half().float(), b)
        torch.testing.assert_close(rounded(weight, x, b), target, rtol=2e-5, atol=2e-5)
        info = cache_info(session)
        assert info.images == 1 and info.bytes == len(image.data)
        assert info.successful_calls == initial.successful_calls + 3
        assert info.avoided_bytes == initial.avoided_bytes + len(image.data) * 2
        if session.module is not None:
            assert info == cache_info(session, backend=True)
    assert cache_info(session).bytes == 0 and weight.closed
    layer = Linear(session, image, rank=2, adapter_scale=.75, train_bias=True)
    with torch.no_grad():
        layer.up.normal_(0, .2)
        layer.bias.copy_(b)
    actual = layer(x)
    target = F.linear(x, dense, layer.bias) + .75 * F.linear(F.linear(x, layer.down), layer.up)
    adapter = compare(actual, target, (x, layer.bias, layer.down, layer.up))
    layer.release()
    final = cache_info(session)
    assert final.images == final.bytes == 0
    assert final.avoided_bytes == initial.avoided_bytes + len(image.data) * 3
    if session.module is not None:
        assert final == cache_info(session, backend=True)
    return dict(projection=errors, adapter=adapter, bytes=len(image.data), digest=image.sha256,
                avoided=final.avoided_bytes, stats=session.stats())


if __name__ == "__main__":
    aigpu_torch.register()
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(exercise(session), sort_keys=True), flush=True)
