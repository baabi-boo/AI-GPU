# SPDX-License-Identifier: Apache-2.0
"""Reference projection and head-normalization pullbacks for host and RV64."""

from dataclasses import asdict
import json
import os

import torch
import torch.nn.functional as F

import aigpu_torch
from aigpu_torch.kernels import Rotation, Session
from aigpu_torch.qkv import Layout, Streams, Transform


def _split(x, g):
    b, t, _ = x.shape
    nq = g.heads * g.width
    nk = g.kv_heads * g.width
    if not g.grouped:
        q, k, v = x[..., :nq], x[..., nq:nq + nk], x[..., nq + nk:]
    else:
        columns = g.width * g.ratio
        z = x.view(b, t, g.kv_heads, -1)
        q, k, v = z[..., :columns], z[..., columns:columns + g.width], z[..., -g.values:]
    return (q.reshape(b, t, g.heads, g.width), k.reshape(b, t, g.kv_heads, g.width),
            v.reshape(b, t, g.kv_heads, g.values))


def _apply_rotation(tensor, config, pairs, ids, enabled):
    rot = config or Rotation()
    if ids is None:
        ids = torch.arange(tensor.shape[1]).expand(*tensor.shape[:2])
    else:
        ids = ids.long() - rot.first_position
    if enabled is not None:
        ids = torch.where(enabled.bool(), ids, 0)
    cos, sin = pairs[ids].unsqueeze(2).unbind(-1)
    first = rot.first_feature
    last = first + 2 * pairs.shape[1]
    x = tensor[..., first:last]
    if rot.pairing == "interleaved":
        low, high = x[..., 0::2], x[..., 1::2]
    else:
        low, high = x.chunk(2, dim=-1)
    y, z = low * cos - high * sin, high * cos + low * sin
    joined = (torch.stack((y, z), dim=-1).flatten(-2)
              if rot.pairing == "interleaved" else torch.cat((y, z), dim=-1))
    return torch.cat((tensor[..., :first], joined, tensor[..., last:]), dim=-1)


def reference(op, input, *, residual=None, beta=1., bias=None, rotary=None,
              enabled=None, position_ids=None, **params):
    x = input
    if residual is not None:
        x = x + residual * beta
    if bias is not None:
        x = x + bias
    result = []
    for name, stream in zip("qkv", _split(x, op.layout), strict=True):
        if name != "v":
            if op.normalization == "rms":
                stream = F.rms_norm(stream, (op.layout.width,), eps=op.epsilon)
            elif op.normalization == "layer":
                stream = F.layer_norm(stream, (op.layout.width,), eps=op.epsilon)
            gain = params.get(name + "_gain")
            shift = params.get(name + "_bias")
            if gain is not None:
                stream = stream * (gain + float(op.unit_offset))
            if shift is not None:
                stream = stream + shift
            if rotary is not None:
                stream = _apply_rotation(stream, op.rotation, rotary, position_ids, enabled)
        if enabled is not None:
            stream = torch.where(enabled[:, :, None, None].bool(), stream, 0.)
        if op.order == "head_major":
            stream = stream.transpose(1, 2)
        result.append(stream)
    return Streams(*result)


def inputs(op, batch=1, time=3):
    g = op.layout
    shape = (batch, time, g.channels)
    result = dict(input=torch.randn(shape), residual=torch.randn(shape), bias=torch.randn(g.channels))
    result.update({name: torch.randn(size) for name, size in op.parameter_shapes().items()})
    if op.rotation is not None:
        rot = op.rotation
        pairs = (g.width - rot.first_feature) // 2
        result["rotary"] = rot.table(3, pairs * 2)
        grid = torch.arange(batch * time).reshape(batch, time)
        result["position_ids"] = grid.square() % 3 + rot.first_position
        result["enabled"] = grid % 4 != 0
        result["position_ids"][~result["enabled"]] = (1 << 32) - 1
    return result


def trial(session, op, sources, *, device="aigpu:1", beta=-.25):
    def copy(where):
        return {k: v.to(where, copy=True).requires_grad_(v.is_floating_point())
                for k, v in sources.items()}

    x = copy("cpu")
    y = copy(device)
    expected = reference(op, beta=beta, **x)
    estimate = op.estimate(session, beta=beta, **y)
    result = op(session, beta=beta, **y)
    grad = tuple(torch.randn_like(z) for z in expected)
    torch.autograd.backward(expected, grad)
    torch.autograd.backward(result, tuple(z.to(device) for z in grad))
    errors = {}

    def compare(name, actual, wanted):
        values = actual.detach().cpu()
        torch.testing.assert_close(values, wanted, rtol=5e-5, atol=2e-5)
        errors[name] = (values - wanted.detach()).abs().max().item()

    for name in Streams._fields:
        compare(name, getattr(result, name), getattr(expected, name))
    for name, value in x.items():
        if value.requires_grad:
            compare("d_" + name, y[name].grad, value.grad)
    return dict(errors=errors, estimate=asdict(estimate))


def main():
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            torch.manual_seed(217)
            spec = Transform(Layout(2, 1, 5, 3, True), normalization="rms", per_head=True,
                             unit_offset=True, rotation=Rotation(23, 1, "split_half"))
            case = trial(session, spec, inputs(spec, time=5))
            print(json.dumps({**case, "stats": session.stats()}, allow_nan=False))


if __name__ == "__main__":
    main()
