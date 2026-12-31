# SPDX-License-Identifier: Apache-2.0
"""Compare calibration inputs with PyTorch hooks on eager local Transformers."""

from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from aigpu_serve import Storage
from aigpu_serve.quantize import Conversion, Recipe, SamplingLimits, calibrate, convert


DOCS = ((1, 8, 3, 5, 1, 7), (1, 13, 17, 21, 3), (15, 8, 14, 1))


def compare(torch, transformers, family, options):
    cfg = getattr(transformers, family + "Config")(
        vocab_size=32, hidden_size=32, intermediate_size=48, num_hidden_layers=2,
        num_attention_heads=4, num_key_value_heads=2, max_position_embeddings=48,
        bos_token_id=1, eos_token_id=2, tie_word_embeddings=False, **options)
    cfg._attn_implementation = "eager"
    torch.manual_seed(174)
    model = getattr(transformers, family + "ForCausalLM")(cfg).eval()
    counts = defaultdict(list)
    with TemporaryDirectory() as directory:
        path = Path(directory) / "source"
        model.save_pretrained(path, safe_serialization=True, max_shard_size="12KB")
        storage = Storage(chunk_bytes=32 * cfg.intermediate_size * 4, cache_bytes=256 << 10)
        measured = calibrate(path, DOCS, limits=SamplingLimits(chunk=3), storage=storage)
        modules = dict(model.named_modules())
        with ExitStack() as stack:
            for key in measured.projections:
                layer = modules[key.removesuffix(".weight")]

                def observe(module, args, name=key):
                    x = args[0].detach().cpu().double()
                    counts[name].append(x.reshape(-1, x.shape[-1]).clone())

                stack.callback(layer.register_forward_pre_hook(observe).remove)
            with torch.inference_mode():
                for doc in DOCS:
                    model(torch.tensor([doc]), use_cache=False)
        peak_error = mean_error = 0.
        channels = rows = 0
        for key, observed in measured.observations:
            if not counts[key]:
                if observed.rows:
                    raise AssertionError(f"unexpected activation at {key}")
                continue
            x = torch.cat(counts[key], dim=0)
            if len(x) != observed.rows:
                raise AssertionError(f"activation count differs at {key}")
            if len(x) == 0:
                continue
            square = (x ** 2).mean(0).numpy()
            peak = x.abs().amax(0).numpy()
            np.testing.assert_allclose(observed.energy(), square, rtol=5e-5, atol=2.e-6, err_msg=key)
            np.testing.assert_allclose(observed.peak, peak, rtol=3e-5, atol=2.e-6, err_msg=key)
            peak_error = max(peak_error, float(np.abs(peak - observed.peak).max()))
            mean_error = max(mean_error, float(np.abs(square - observed.energy()).max()))
            rows += len(x)
            channels += observed.width
        result = convert(path, Path(directory) / "output",
                         Recipe(bits=3, group_size=8, reorder=True, clip_steps=1),
                         storage=storage, calibration=measured, options=Conversion(max_shard_bytes=12288))
        result.verify()
        print(family, "projections", len(measured.observations), "rows", rows,
              "channels", channels, "peak error", peak_error, "mean square error", mean_error,
              "bytes", result.layout.source_bytes, "to", result.layout.output_bytes)


def main():
    import torch
    import transformers

    print("PyTorch", torch.__version__, "Transformers", transformers.__version__)
    torch.set_num_threads(1)
    compare(torch, transformers, "Llama", {"attention_bias": True, "mlp_bias": True})
    compare(torch, transformers, "Qwen2", {"rope_theta": 1000000.})
    compare(torch, transformers, "Qwen2Moe", dict(num_experts=4, num_experts_per_tok=2,
            moe_intermediate_size=16, shared_expert_intermediate_size=16, decoder_sparse_step=2))


if __name__ == "__main__":
    main()
