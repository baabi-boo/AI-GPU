# SPDX-License-Identifier: Apache-2.0
"""B2 weighted sparse training and compact maximum pooling on RV64."""

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.embedding import Derivatives, EmbeddingBag, RowWiseAdagrad, evaluate
from aigpu_torch.kernels import Session
from aigpu_torch.precision import Recipe, encode


def compare(actual, expected):
    actual = actual.detach().cpu()
    expected = expected.detach().cpu()
    torch.testing.assert_close(actual, expected, rtol=2e-5, atol=1e-6)
    return (actual - expected).abs().max().item()


def exercise(session, table, plane):
    ids = torch.tensor([2, 3, 2, 0, 3, 1, 3, 2, 4])
    offsets = torch.tensor([0, 3, 3, 5, 8, 9])
    samples = torch.tensor([.5, .25, .75, .125, .5, 1., 1., .5, .25])
    options = dict(mode="sum", padding_idx=3, include_last_offset=True)
    layer = EmbeddingBag.from_pretrained(session, table.clone(), sparse=True, freeze=False, **options)
    opt = RowWiseAdagrad(layer.weight, lr=.0625, eps=1e-5)
    reference = table.clone()
    accumulator = torch.zeros(len(table), 1)
    errors, losses, rows = [], [], []
    for _ in range(3):
        opt.zero_grad()
        gains = samples.clone().requires_grad_()
        actual = layer(ids, offsets, gains)
        loss = actual.square().mean()
        loss.backward()
        losses.append(loss.item())

        expected_gains = samples.clone().requires_grad_()
        expected = F.embedding_bag(ids, reference.requires_grad_(), offsets,
                                   per_sample_weights=expected_gains, **options)
        grad, d_gain = torch.autograd.grad(expected.square().mean(), (reference, expected_gains))
        error = max(compare(actual, expected), compare(layer.weight.grad.to_dense(), grad),
                    compare(gains.grad, d_gain))
        step = opt.step()
        rows.append(step.rows)
        accumulator.add_(grad.square().mean(1, keepdim=True))
        reference = reference.detach() - .0625 * grad / (accumulator.sqrt() + 1e-5)
        errors.append(max(error, compare(layer.weight, reference),
                          compare(opt.accumulator(), accumulator.view(-1))))
    if not losses[-1] < losses[0] or rows != [4, 4, 4]:
        raise AssertionError((losses, rows))

    x = plane.dequantize().requires_grad_()
    target = F.embedding_bag(ids, x, offsets, mode="max", padding_idx=3, include_last_offset=True)
    upstream = torch.arange(target.numel()).float().view_as(target) / target.numel()
    target.backward(upstream)
    request = evaluate(session, ids.to("aigpu:1"), plane, offsets.to("aigpu:1"), mode="max",
                       padding_idx=3, include_last_offset=True, winners=True,
                       upstream=upstream.to("aigpu:1"), derivatives=Derivatives(table=True, sparse=True))
    packed_error = max(compare(request.output, target), compare(request.table_gradient.dense(), x.grad))
    if request.report.empty_bags != 1 or request.winners[1].ne(-1).any().item():
        raise AssertionError(request.report)
    return dict(losses=losses, rows=rows, errors=errors, packed_error=packed_error,
                stats=session.stats())


def main():
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    lib = os.environ["AIGPU_TORCH_LIBRARY"]
    torch.manual_seed(501)
    table = torch.randn(6, 5)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(lib, module) as session:
            plane = encode(session, table, Recipe("nvfp4"), columns=True, restore=False).columns
            print(json.dumps(exercise(session, table, plane), allow_nan=False))


if __name__ == "__main__":
    main()
