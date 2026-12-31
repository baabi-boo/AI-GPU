# SPDX-License-Identifier: Apache-2.0
"""Run a compiled depthwise image encoder and decoder with a real B2 warp schedule."""

import copy
from dataclasses import asdict
import json
import os

import torch
from torch import nn

from aigpu_cc import conv, rv64, simt
from aigpu_torch.fx import Backend


def exercise(backend):
    torch._dynamo.reset()
    torch.manual_seed(703)
    model = nn.Sequential(
        nn.Conv2d(2, 4, (2, 2), stride=(1, 2), groups=2),
        nn.ReLU(),
        nn.ConvTranspose2d(4, 2, 2, stride=(1, 2), groups=2, output_padding=(0, 1)),
    ).half()
    with torch.no_grad():
        for value in model.parameters():
            value.copy_(torch.randint(-3, 4, value.shape) / 4.)
    x = (torch.randint(-3, 4, (1, 2, 3, 5)) / 4.).half().requires_grad_()
    reference = copy.deepcopy(model).double()
    sample = x.detach().double().requires_grad_()
    hidden = reference[:2](sample)
    # PyTorch propagates a half-precision gradient through the
    # intermediate activation between the two FP32 accumulations.
    hidden.register_hook(lambda g: g.half().double())
    expected = reference[2](hidden)
    actual = backend.compile(model)(x)
    # Control the upstream as well as the operands. These small dyadic
    # products and their sums are exactly representable through FP16.
    delta = (torch.randint(-2, 3, expected.shape) / 4.).half()
    expected.backward(delta.double(), retain_graph=True)
    actual.backward(delta, retain_graph=True)
    pairs = {"output": (actual, expected), "input_gradient": (x.grad, sample.grad)}
    for name, parameter in model.named_parameters():
        pairs[name] = parameter.grad, reference.get_parameter(name).grad
    errors = {}
    for name, (got, want) in pairs.items():
        torch.testing.assert_close(got.double(), want, atol=0., rtol=0.)
        errors[name] = (got.detach().double() - want.detach()).abs().max().item()
    # A random sensitivity also tests operand rounding at that
    # boundary. Half-precision CPU convolutions can use a different
    # accumulation order, so round the independent FP64 reductions.
    torch.manual_seed(642)
    random = torch.randn_like(actual)
    native_grads = torch.autograd.grad(actual, (x, *model.parameters()), random)
    expected_grads = torch.autograd.grad(expected, (sample, *reference.parameters()), random.double())
    for i, (got, want) in enumerate(zip(native_grads, expected_grads, strict=True)):
        torch.testing.assert_close(got, want.half(), atol=0., rtol=0.)
        errors[f"rounded_gradient_{i}"] = (got - want.half()).abs().max().item()
    runs = backend.invocations[-3:]
    assert [v.phase for v in runs] == ["forward", "backward", "backward"]
    if backend.target == "simx-rv64":
        assert all(v.launches and v.instructions and v.result_digest for v in runs)
    report = dict(errors=errors, runs=[asdict(r) for r in runs])
    graphs = [build.program.graph for build in backend.compilations[-2:]]
    report["spatial"] = [[n.kind for n in graph.nodes if n.kind.startswith("conv2d")] for graph in graphs]
    assert report["spatial"][0] == ["conv2d", "conv2d_dx"]
    assert sorted(report["spatial"][1]) == ["conv2d", "conv2d_dw", "conv2d_dw", "conv2d_dx"]
    return report


if __name__ == "__main__":
    policy = conv.Policy(simt.WarpPolicy(staging="direct"))
    options = rv64.Options(block=8, conv=policy)
    for reuse in (False, True):
        with Backend.simx(os.environ["AIGPU_FX_BUILD"], os.environ["AIGPU_FX_CACHE"],
                          runtime=os.environ.get("AIGPU_FX_RUNTIME"), options=options,
                          require_cached=reuse) as session:
            print(json.dumps(exercise(session), allow_nan=False), flush=True)
            if reuse:
                assert all(c.cached for c in session.compilations)
