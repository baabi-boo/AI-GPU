# SPDX-License-Identifier: Apache-2.0
"""Independent CPU word reconstruction and eager Transformers logit comparison."""

import argparse
from contextlib import nullcontext
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from aigpu_serve import Decoder, ModelOptions, Storage

from awq_fixture import awq_data
from packed_fixture import write


def torch_weights(directory, torch):
    from safetensors.torch import load_file

    def expand(word):
        shifts = torch.arange(0, 32, 4, dtype=torch.int64)
        fields = (word.to(torch.int64).unsqueeze(-1) >> shifts) & 15
        return fields[:, :, [0, 4, 1, 5, 2, 6, 3, 7]].reshape(len(word), -1)

    tensors = {}
    for path in directory.glob("*.safetensors"):
        tensors.update(load_file(path))
    names = [name.removesuffix("qweight") for name in tensors if name.endswith(".qweight")]
    if not names:
        raise AssertionError("expected packed matrices")
    values = 0
    for prefix in names:
        codes = expand(tensors.pop(prefix + "qweight"))
        zeros = expand(tensors.pop(prefix + "qzeros"))
        scales = tensors.pop(prefix + "scales").float()
        group = codes.shape[0] // len(zeros)
        zero = zeros.repeat_interleave(group, dim=0)
        scale = scales.repeat_interleave(group, dim=0)
        tensors[prefix + "weight"] = ((codes - zero).float() * scale).T.contiguous()
        values += codes.numel()
    return tensors, len(names), values


def compare(root, family, cls, args, backend, torch, transformers):
    config = getattr(transformers, cls + "Config")(
        vocab_size=32, hidden_size=16, num_hidden_layers=2, intermediate_size=24,
        num_attention_heads=2, num_key_value_heads=1, max_position_embeddings=32,
        tie_word_embeddings=False, bos_token_id=1, eos_token_id=2, pad_token_id=0, **args)
    config._attn_implementation = "eager"
    raw, packed, dense = awq_data(family, group=8, **config.to_dict())
    folder = root / family
    write(folder, raw, packed, shard=4096)
    weights, projections, elements = torch_weights(folder, torch)
    if set(weights) != set(dense):
        raise AssertionError("reconstructed tensor inventory differs")
    for name, value in weights.items():
        np.testing.assert_array_equal(value.numpy(), dense[name], err_msg=name)
    model = getattr(transformers, cls + "ForCausalLM")(config).eval()
    model.load_state_dict(weights, strict=True)
    ids = (1, 3, 17, 9, 2)
    with torch.inference_mode():
        reference = model(torch.tensor([ids]), use_cache=False).logits[0].numpy()
    before = backend.calls if backend is not None else 0
    with Decoder.open(folder, options=ModelOptions(page_size=3),
                      storage=Storage(chunk_bytes=192, cache_bytes=8192), attention=backend) as decoder:
        actual = decoder.logits(ids, chunk=len(ids))
        if len(decoder.weights.packed_names) != projections:
            raise AssertionError("wrong projection count")
    np.testing.assert_allclose(actual, reference, rtol=3e-5, atol=3e-6)
    np.testing.assert_array_equal(actual.argmax(1), reference.argmax(1))
    calls = backend.calls - before if backend is not None else 0
    if backend is not None and calls != config.num_hidden_layers:
        raise AssertionError("native attention not used for each layer")
    print(family, "packed", projections, "values", elements, "logits", actual.size,
          "max error", float(np.max(np.abs(actual - reference))), "native calls", calls)


def main():
    import torch
    import transformers

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simx", type=Path, nargs=2, metavar=("LIBRARY", "MODULE"))
    args = parser.parse_args()
    torch.set_num_threads(1)
    print("PyTorch", torch.__version__, "Transformers", transformers.__version__)
    context = nullcontext()
    if args.simx:
        from aigpu_serve.native_attention import NativeAttention

        if os.environ.get("VORTEX_DRIVER") != "simx":
            raise RuntimeError("set VORTEX_DRIVER=simx")
        context = NativeAttention(*args.simx)
    with TemporaryDirectory() as directory, context as backend:
        for family, cls, options in (
                ("llama", "Llama", {"attention_bias": True, "mlp_bias": True}),
                ("qwen2", "Qwen2", {}),
                ("qwen2_moe", "Qwen2Moe", dict(num_experts=4, num_experts_per_tok=2,
                 moe_intermediate_size=8, shared_expert_intermediate_size=16, decoder_sparse_step=2))):
            compare(Path(directory), family, cls, options, backend, torch, transformers)


if __name__ == "__main__":
    main()
