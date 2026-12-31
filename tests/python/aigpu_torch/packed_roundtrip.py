# SPDX-License-Identifier: Apache-2.0
"""Packed E4M3FN projections, E5M2 upstream and dynamic-scale training on RV64."""

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels import Session
from aigpu_torch.optim import DynamicScale, Optimizer
from aigpu_torch.packed import Linear, linear
from aigpu_torch.precision import Recipe, encode


def compare(actual, reference):
    actual = actual.detach().cpu()
    reference = reference.detach().cpu()
    torch.testing.assert_close(actual, reference, rtol=3e-5, atol=2e-6)
    return (actual - reference).abs().max().item()


def shared(session, packed):
    x = torch.tensor([[[1., -.2, .6]], [[.4, -1., .9]]], requires_grad=True)
    expected_bias = torch.zeros(2, requires_grad=True)
    expected = F.linear(x, packed.dequantize(), expected_bias)
    expected.backward(expected.detach())

    value = x.detach().to("aigpu:1").requires_grad_()
    bias = torch.zeros(2, device=value.device, requires_grad=True)
    result = linear(session, value, packed, bias, batches=2, shared=("weight", "bias"))
    result.backward(expected.detach().to(value.device))
    return max(compare(result, expected), compare(value.grad, x.grad), compare(bias.grad, expected_bias.grad))


def trial(session, packed):
    torch.manual_seed(51)
    recipe = Recipe(mode="fixed", initial=.03125)
    policy = {"weight": recipe, "input": recipe,
              "upstream": Recipe("e5m2", mode="fixed", initial=.125)}
    layer = Linear(session, 3, 2, device="aigpu:1", recipes=policy, columns=("weight",))
    with torch.no_grad():
        layer.weight.copy_(torch.tensor([[.25, -.125, .375], [0., .5, -.25]]))
        layer.bias.copy_(torch.tensor([.25, -.25]))
    reference = [v.detach().cpu().requires_grad_() for v in layer.parameters()]
    native = Optimizer(session, layer.parameters(), algorithm="sgd", momentum=.5, lr=.125,
                       dynamic_scale=DynamicScale(initial=8., interval=2))
    oracle = torch.optim.SGD(reference, momentum=.5, lr=.125)
    x = torch.tensor([[.5, -.7, 1.], [-.4, .2, -.9]])
    target = torch.tensor([[.1, .6], [-.3, -.4]])
    values = x.to("aigpu:1").requires_grad_()
    losses = []
    errors = []
    scales = []

    def quantize(value):
        return (value.detach() * 32.).to(torch.float8_e4m3fn).float() / 32.

    for _ in range(3):
        oracle.zero_grad()
        native.zero_grad()
        values.grad = None
        scale = native.get_scale()
        scales.append(scale)
        x32 = quantize(x).requires_grad_()
        w32 = quantize(reference[0]).requires_grad_()
        expected = F.linear(x32, w32, reference[1])
        ref_loss = (expected - target).square().mean()
        dy, = torch.autograd.grad(ref_loss * scale, expected, retain_graph=True)
        expected.backward((dy * 8.).to(torch.float8_e5m2).float() / 8.)
        reference[0].grad = w32.grad
        result = layer(values)
        loss = (result - target.to(result.device)).square().mean()
        losses.append(loss.item())
        native.scale(loss).backward()
        miss = [compare(result, expected), compare(loss, ref_loss), compare(values.grad, x32.grad)]
        for param, ref in zip(layer.parameters(), reference, strict=True):
            miss.append(compare(param.grad, ref.grad))
            ref.grad.div_(scale)
        native.step()
        oracle.step()
        for param, ref in zip(layer.parameters(), reference, strict=True):
            miss.append(compare(param, ref))
        errors.append(max(miss))
    if losses[-1] >= losses[0] or scales != [8., 8., 16.]:
        raise AssertionError((losses, scales))
    return dict(losses=losses, errors=errors, scales=scales,
                shared_error=shared(session, packed), stats=session.stats())


def main():
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    library = os.environ["AIGPU_TORCH_LIBRARY"]
    with Session(library) as host:
        weight = torch.tensor([[.2, .3, .4], [-.1, .3, -.5]])
        packed = encode(host, weight, Recipe("nvfp4"), columns=True, restore=False).columns
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(library, module) as session:
            print(json.dumps(trial(session, packed), allow_nan=False))


if __name__ == "__main__":
    main()
