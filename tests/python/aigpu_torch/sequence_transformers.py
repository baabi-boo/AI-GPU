# SPDX-License-Identifier: Apache-2.0
"""Optional offline Transformers comparisons with tiny randomly initialized mixers."""

import os

import torch
from transformers import Mamba2Config
from transformers.models.mamba2.modeling_mamba2 import Mamba2Mixer

from aigpu_torch.kernels import Session
from aigpu_torch.sequence import Layout, Mixer, Stream


def compare(session, groups, use_bias):
    torch.manual_seed(565)
    config = Mamba2Config(hidden_size=8, expand=2, num_heads=4, head_dim=4, state_size=3,
                          n_groups=groups, chunk_size=4, use_bias=use_bias, conv_kernel=3)
    host = Mamba2Mixer(config, 0)
    layer = Mixer(session, Layout.from_config(config.to_dict()), stream=Stream(3))
    layer.import_weights(host.state_dict())
    input = torch.randn(2, 7, 8, requires_grad=True)
    x = input.detach().clone().requires_grad_()
    reference = host(input)
    result = layer(x).output
    dy = torch.randn_like(reference)
    reference.backward(dy)
    result.backward(dy)
    params = layer.parameters_by_key()
    errors = []
    for value, target in [(result, reference), (x.grad, input.grad)] + [
            (params[k].grad, p.grad) for k, p in host.named_parameters()]:
        torch.testing.assert_close(value, target, atol=2.e-5, rtol=5.e-5)
        errors.append((value - target).abs().max().item())
    print("Mamba2", groups, use_bias, len(errors), max(errors))


if __name__ == "__main__":
    with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
        for groups in (1, 2):
            for use_bias in (False, True):
                compare(session, groups, use_bias)
