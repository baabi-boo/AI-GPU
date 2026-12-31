# SPDX-License-Identifier: Apache-2.0
"""Optional offline PEFT/Transformers interoperability check using fresh random weights."""

from copy import deepcopy
from pathlib import Path
import tempfile

import numpy as np
import torch
from peft import LoraConfig, PeftModel, get_peft_model
from transformers import LlamaConfig, LlamaForCausalLM, Qwen2Config, Qwen2ForCausalLM

from aigpu_serve import ArrayWeights, Decoder, ModelConfig, ModelOptions
from aigpu_serve.adapters import Blend, OverlayWeights, load_peft, save_peft

from model_fixture import base


def reference(directory, family, tied):
    params = base(family, tie_word_embeddings=tied)
    if family == "qwen2":
        params.update(rope_theta=10000., attention_bias=True)
        model = Qwen2ForCausalLM(Qwen2Config(**params))
    else:
        model = LlamaForCausalLM(LlamaConfig(**params))
    config = ModelConfig.from_dict(params)
    values = {name: tensor.detach().numpy().copy() for name, tensor in model.state_dict().items()}
    second = deepcopy(model)
    targets = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj",
               "down_proj", "lm_head", "embed_tokens"]
    spec = LoraConfig(r=2, lora_alpha=3, use_rslora=True, target_modules=targets,
                      task_type="CAUSAL_LM", rank_pattern={"layers.1.self_attn.k_proj": 3},
                      alpha_pattern={"v_proj": 1.25}, lora_dropout=.3)
    tuned = get_peft_model(model, spec)
    tuned.eval()
    with torch.no_grad():
        for name, param in tuned.named_parameters():
            if "lora_" in name:
                param.normal_(std=.08)
    tuned.save_pretrained(directory / "source", save_embedding_layers=False)
    adapter = load_peft(directory / "source", config)
    assert len(adapter) == 16
    assert adapter["model.layers.1.self_attn.k_proj"].rank == 3
    assert adapter["model.layers.0.self_attn.v_proj"].alpha == 1.25
    path = save_peft(directory / "export", adapter)
    restored = PeftModel.from_pretrained(second, path, local_files_only=True)
    restored.eval()
    ids = [1, 7, 4, 11, 3, 16, 2, 1, 1]
    with torch.inference_mode():
        inputs = torch.tensor([ids])
        expected = tuned(inputs, use_cache=False).logits[0].numpy()
        replay = restored(inputs, use_cache=False).logits[0].numpy()
        np.testing.assert_array_equal(expected, replay)
    options = ModelOptions(page_size=2, query_tile=2, attention_splits=2)
    with ArrayWeights(config, values) as weights:
        merged = OverlayWeights(weights, Blend.single(adapter))
        with Decoder(merged, options=options) as decoder:
            actual = decoder.logits(ids, chunk=3)
        np.testing.assert_allclose(actual, expected, rtol=3e-5, atol=3e-6)
        difference = float(np.max(np.abs(actual - expected)))
    print(f"{family}, tied={tied}, {len(adapter)} modules, {actual.size} scores, "
          f"max abs error {difference:.8g}, PEFT reload bit exact")


if __name__ == "__main__":
    torch.set_num_threads(1)
    torch.manual_seed(852)
    for family, tied in (("llama", False), ("llama", True), ("qwen2", False)):
        with tempfile.TemporaryDirectory() as tmp:
            reference(Path(tmp), family, tied)
