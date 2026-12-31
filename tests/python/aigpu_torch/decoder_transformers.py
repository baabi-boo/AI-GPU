# SPDX-License-Identifier: Apache-2.0
"""Optional offline comparisons to locally initialized Transformers decoders."""

from __future__ import annotations

import json
import os

import torch
import torch.nn.functional as F
from transformers import LlamaConfig, LlamaForCausalLM, Qwen2Config, Qwen2ForCausalLM

from aigpu_torch.decoder import Decoder, Options
from aigpu_torch.kernels import Session


def compare(session, config_class, model_class, tied):
    torch.manual_seed(341)
    config = config_class(vocab_size=31, hidden_size=16, num_attention_heads=4,
                          num_key_value_heads=2, intermediate_size=23,
                          num_hidden_layers=2, max_position_embeddings=17,
                          bos_token_id=0, eos_token_id=1, pad_token_id=2, tie_word_embeddings=tied)
    config._attn_implementation = "eager"
    oracle = model_class(config).eval()
    tokens = torch.randint(3, 31, (2, 7))
    values = {key: value.detach().numpy() for key, value in oracle.named_parameters()}
    options = Options(grouped=True, checkpoint_layers=True)
    model = Decoder.from_arrays(session, config.to_dict(), values, options=options)
    scores = oracle(tokens).logits
    result = model.next_token(tokens, logits=True)
    expected = F.cross_entropy(scores[:, :-1].flatten(0, 1), tokens[:, 1:].flatten())
    torch.testing.assert_close(scores, result.language.logits, rtol=1.e-5, atol=3.e-6)
    torch.testing.assert_close(expected, result.loss, rtol=1.e-5, atol=3.e-6)
    expected.backward()
    result.loss.backward()
    gradients = model.arrays(gradients=True)
    if gradients.keys() != values.keys():
        raise AssertionError("gradient inventory mismatch")
    largest = 0.
    for key, param in oracle.named_parameters():
        gradient = torch.from_numpy(gradients[key])
        torch.testing.assert_close(param.grad, gradient, atol=3.e-6, rtol=1.e-4, msg=key)
        largest = max(largest, (param.grad - gradient).abs().max().item())
    return dict(model=config.model_type, tied=tied, loss=result.loss.item(),
                max_gradient_error=largest, parameters=len(gradients))


if __name__ == "__main__":
    with Session(os.environ["AIGPU_TORCH_LIBRARY"]) as session:
        for config, model in ((LlamaConfig, LlamaForCausalLM), (Qwen2Config, Qwen2ForCausalLM)):
            for tied in (False, True):
                print(json.dumps(compare(session, config, model, tied), allow_nan=False))
