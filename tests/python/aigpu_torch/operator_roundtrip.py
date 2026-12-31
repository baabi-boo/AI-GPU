# SPDX-License-Identifier: Apache-2.0
"""Exercise the native FP32 pullback through a real PyTorch autograd graph."""

import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels.operators import Operator, linear, normalize, pointwise, softmax
from aigpu_torch.kernels.session import Session


def exercise(session, *, device="aigpu"):
    torch.manual_seed(456)
    if session.module is not None:
        # A one-lane projection makes the largest download much larger
        # than the two sources. Publication and readback coexist in RAM.
        size = 1024
        column = torch.ones(size, 1)
        estimate = Operator("linear").estimate(session, column, weight=column)
        assert estimate.outputs == size * size * 4
        assert estimate.scratch >= 2 * estimate.outputs
        assert session.stats()["attempted"] == 0
    values = [torch.randn(2, 5), torch.randn(4, 5), torch.randn(4), torch.randn(2, 5),
              torch.randn(4, 2), torch.randn(2, 4), torch.randn(4), torch.randn(4)]
    host = [x.requires_grad_() for x in values]
    trial = [x.detach().to(device, copy=True).requires_grad_() for x in values]

    x, w, bias, down, up, gate, gain, offset = host
    z = (F.linear(x, w) + .15 * F.linear(F.linear(x, down), up)) * .7 + bias
    projected = F.gelu(z, approximate="tanh") * gate
    normalized = F.layer_norm(projected, (4,), gain, offset, eps=1e-4)
    target = F.log_softmax(2. * torch.tanh(normalized / 2.), dim=-1)
    reference = F.silu(target)
    seed = torch.randn_like(reference)
    reference.backward(seed)

    x, w, bias, down, up, gate, gain, offset = trial
    op = Operator("linear", "gelu_tanh", alpha=.7, adapter=.15)
    footprint = op.estimate(session, x, weight=w, bias=bias, down=down, up=up, gate=gate)
    y = linear(session, x, w, bias, down=down, up=up, adapter=.15, gate=gate,
               alpha=.7, activation="gelu_tanh")
    norm = normalize(session, y, gain, offset, epsilon=1e-4)
    logs = softmax(session, norm, log=True, cap=2.)
    value = pointwise(session, logs, "silu")
    value.backward(seed.to(device))
    torch.testing.assert_close(value.cpu(), reference, atol=2e-5, rtol=3e-5)
    errors = []
    for actual, expected in zip(trial, host, strict=True):
        left = actual.grad.cpu()
        right = expected.grad
        torch.testing.assert_close(left, right, atol=4e-5, rtol=1e-4)
        errors.append(float((left - right).abs().max()))
    assert session.calls()[-1].footprint == footprint
    assert (footprint.device > 0) == (session.module is not None)
    return {"forward_error": float((value.detach().cpu() - reference.detach()).abs().max()),
            "derivative_errors": errors, "footprint": footprint.as_record(), "run": session.stats()}


if __name__ == "__main__":
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    library = os.environ["AIGPU_TORCH_LIBRARY"]
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(library, module) as backend:
            print(json.dumps(exercise(backend, device="aigpu:1")), flush=True)
        assert backend.closed
