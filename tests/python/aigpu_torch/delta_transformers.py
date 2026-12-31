# SPDX-License-Identifier: Apache-2.0
"""Offline weight import and first derivatives against small Transformers delta mixers."""

import os

import torch
from transformers.models.qwen3_next.configuration_qwen3_next import Qwen3NextConfig
from transformers.models.qwen3_next.modeling_qwen3_next import Qwen3NextGatedDeltaNet

from aigpu_torch.kernels import Session
from aigpu_torch.sequence import DeltaLayout, DeltaMixer, Stream


def example(session, width, heads, groups, keys, size, kernel, length):
    config = Qwen3NextConfig(
        hidden_size=width, num_hidden_layers=1, layer_types=["linear_attention"],
        linear_num_value_heads=heads, linear_num_key_heads=groups, linear_key_head_dim=keys,
        linear_value_head_dim=size, linear_conv_kernel_dim=kernel, rms_norm_eps=1.e-5,
    )
    oracle = Qwen3NextGatedDeltaNet(config, 0)
    layout = DeltaLayout.from_config(config.to_dict())
    mixer = DeltaMixer(session, layout, stream=Stream(5))
    mixer.import_weights(oracle.state_dict())
    x = torch.randn(2, length, width, requires_grad=True)
    expected = oracle(x)
    result = mixer(x, final=True)
    torch.testing.assert_close(result.output, expected, rtol=2.e-4, atol=2.e-5)
    dy = torch.randn_like(expected)
    reference = torch.autograd.grad(expected, (x, *oracle.parameters()), dy)
    actual = torch.autograd.grad(result.output, (x, *mixer.parameters()), dy)
    original = dict(zip(["input", *dict(oracle.named_parameters())], reference, strict=True))
    copied = dict(zip(["input", *dict(mixer.named_parameters())], actual, strict=True))
    aliases = {"conv1d.weight": "filter.weight", "A_log": "log_a"}
    errors = {}
    for name, value in original.items():
        current = copied[aliases.get(name, name)]
        torch.testing.assert_close(current, value, rtol=5.e-4, atol=8.e-5)
        errors[name] = float((current - value).abs().max())
    print("Qwen3-Next", length, float((result.output - expected).detach().abs().max()), errors)


if __name__ == "__main__":
    torch.manual_seed(638)
    with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
        for args in ((12, 4, 2, 3, 2, 4, 7), (8, 2, 1, 4, 4, 2, 1),
                     (16, 4, 4, 2, 4, 1, 7), (8, 2, 1, 3, 4, 3, 73)):
            example(session, *args)
