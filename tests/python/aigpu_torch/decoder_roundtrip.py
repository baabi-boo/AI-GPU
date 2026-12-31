# SPDX-License-Identifier: Apache-2.0
"""Small full decoder training step against an unfused PyTorch implementation."""

from __future__ import annotations

import json
import os

import torch
from torch.nn import functional as F

import aigpu_torch
from aigpu_torch.decoder import Decoder, Options
from aigpu_torch.kernels import Session


def tiny(**overrides):
    data = dict(model_type="llama", vocab_size=13, hidden_size=8, num_hidden_layers=1,
                num_attention_heads=2, num_key_value_heads=1, intermediate_size=7,
                max_position_embeddings=32, tie_word_embeddings=True, attention_bias=True,
                mlp_bias=True, rms_norm_eps=1.e-5)
    data.update(overrides)
    return data


def reference(weights, tokens):
    layer = "model.layers.0."
    table = weights["model.embed_tokens.weight"]

    def norm(input, name):
        return F.rms_norm(input, (8,), weights[name + ".weight"], eps=1.e-5)

    def project(input, name):
        key = layer + name
        return F.linear(input, weights[key + ".weight"], weights[key + ".bias"])

    def rotate(data):
        angle = torch.arange(data.shape[1])[:, None, None] * torch.tensor([1., .01])
        real, imaginary = data.chunk(2, -1)
        return torch.cat((real * angle.cos() - imaginary * angle.sin(),
                          imaginary * angle.cos() + real * angle.sin()), dim=-1)

    hidden = table[tokens]
    input = norm(hidden, layer + "input_layernorm")
    query, key, value = [project(input, "self_attn." + op + "_proj").unflatten(-1, (-1, 4))
                         for op in ("q", "k", "v")]
    q = rotate(query).transpose(1, 2)
    k = rotate(key).transpose(1, 2)
    v = value.transpose(1, 2)
    scores = q @ k.transpose(-1, -2) * .5
    future = torch.ones(tokens.size(1), tokens.size(1), dtype=torch.bool).triu(1)
    attended = scores.masked_fill(future, -torch.inf).softmax(-1) @ v
    hidden = hidden + project(attended.transpose(1, 2).flatten(2), "self_attn.o_proj")
    input = norm(hidden, layer + "post_attention_layernorm")
    gate = F.silu(project(input, "mlp.gate_proj"))
    hidden = hidden + project(gate * project(input, "mlp.up_proj"), "mlp.down_proj")
    return norm(hidden, "model.norm") @ table.T


def train(session):
    torch.manual_seed(776)
    options = Options(grouped=True, chunk=5)
    model = Decoder(session, tiny(), options=options)
    weights = {name: torch.as_tensor(value).requires_grad_() for name, value in model.arrays().items()}
    model.to("aigpu:1")
    tokens = torch.tensor([[6, 2, 5, 1]])
    expected = reference(weights, tokens)
    oracle = F.cross_entropy(expected[:, :-1].reshape(-1, 13), tokens[:, 1:].reshape(-1))
    oracle.backward()
    result = model.next_token(tokens.to(model.device), logits=True)
    result.loss.backward()
    gradients = model.arrays(gradients=True)
    if gradients.keys() != weights.keys():
        raise AssertionError("incomplete gradient set")
    errors = {}
    for name, tensor in weights.items():
        actual = torch.from_numpy(gradients[name])
        torch.testing.assert_close(actual, tensor.grad, atol=3.e-5, rtol=3.e-5)
        errors[name] = float((actual - tensor.grad).abs().max())
    torch.testing.assert_close(result.language.logits.cpu(), expected, atol=3.e-5, rtol=3.e-5)
    torch.testing.assert_close(result.loss.detach().cpu(), oracle.detach(), atol=3.e-5, rtol=3.e-5)
    with torch.no_grad():
        for p in model.parameters():
            p.add_(p.grad, alpha=-.015)
        loss = model.next_token(tokens.to(model.device)).loss
        if loss.item() >= result.loss.item():
            raise AssertionError("training step did not descend")
    return dict(losses=[result.loss.item(), loss.item()], gradients=len(errors),
                max_gradient_error=max(errors.values()), stats=session.stats())


def main():
    aigpu_torch.register(devices=2, memory_bytes=1 << 25)
    for module in (None, os.environ["AIGPU_TORCH_MODULE"]):
        with Session(os.environ["AIGPU_TORCH_LIBRARY"], module) as session:
            print(json.dumps(train(session), allow_nan=False))


if __name__ == "__main__":
    main()
