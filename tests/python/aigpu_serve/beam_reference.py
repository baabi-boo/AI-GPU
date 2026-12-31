# SPDX-License-Identifier: Apache-2.0
"""Cross-check paged beam search against local Transformers.generate calls."""

from __future__ import annotations

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import torch
import transformers

from aigpu_serve import Decoder, ModelOptions, Request, Sampling
from aigpu_serve.beam import BeamOptions, beam_search

from hf_reference import variants


def compare(folder, family, variant, seed, *, compressed=False, parallel=False):
    setup = dict(vocab_size=43, hidden_size=32, intermediate_size=24, num_hidden_layers=2,
                 num_attention_heads=4, num_key_value_heads=2, max_position_embeddings=48,
                 bos_token_id=1, eos_token_id=2, tie_word_embeddings=False)
    cfg = getattr(transformers, family + "Config")(**{**setup, **variant})
    cfg._attn_implementation = "eager"
    torch.manual_seed(seed)
    reference = getattr(transformers, family + "ForCausalLM")(cfg).eval()
    reference.save_pretrained(folder, safe_serialization=True, max_shard_size="16KB")
    prompt = torch.randint(3, cfg.vocab_size, (1, 9), generator=torch.Generator().manual_seed(seed + 1))
    opts = BeamOptions(width=4, results=4, length_penalty=.7, stopping="never",
                       prefill_chunk=4, decode_batch=3, audit=True)
    length = 7
    with torch.inference_mode():
        gold = reference.generate(
            prompt, attention_mask=torch.ones_like(prompt), num_beams=opts.width,
            num_return_sequences=opts.results, length_penalty=opts.length_penalty,
            early_stopping="never", do_sample=False, max_new_tokens=length, use_cache=False,
            pad_token_id=0, eos_token_id=2, return_dict_in_generate=True, output_scores=True)
    expected = []
    for row in gold.sequences[:, prompt.shape[1]:].tolist():
        expected.append(tuple(row[:row.index(2) + 1] if 2 in row else row))
    req = Request("test", tuple(prompt[0].tolist()), Sampling(max_tokens=length, eos=(2,)))
    model_options = ModelOptions(page_size=4, query_tile=2, attention_splits=2, latent_cache=compressed)
    if parallel:
        from aigpu_serve.parallel import Mesh, ParallelDecoder, ParallelOptions, Transport
        experts = 2 if family.startswith("Deepseek") or family == "Qwen2Moe" else 1
        config = ParallelOptions(mesh=Mesh(3, experts, 2), microbatches=2,
                                 transport=Transport(check_replicas=True, verify_plans=True))
        local = ParallelDecoder.open(folder, options=model_options, pages=24, parallel=config)
    else:
        local = Decoder.open(folder, options=model_options)
    with local:
        result = beam_search(local, req, opts)
    actual = [item.ids for item in result.items]
    if actual != expected:
        raise AssertionError((family, seed, expected, actual))
    scores = np.array([item.score for item in result.items])
    target = gold.sequences_scores.cpu().numpy()
    np.testing.assert_allclose(scores, target, atol=3.e-6, rtol=5.e-6)
    error = float(np.max(np.abs(scores - target)))
    stopped = sum(row[-1] == 2 for row in actual)
    print(f"{family} {seed} matching beams {len(actual)}, EOS {stopped}, "
          f"peak pages {result.usage.peak_pages}, max score error {error:.8g}")
    return len(actual), stopped, error


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--latent-cache", action="store_true")
    parser.add_argument("--parallel", action="store_true")
    args = parser.parse_args()
    torch.set_num_threads(1)
    results = []
    for i, (family, variant) in enumerate(variants()):
        if args.latent_cache and not family.startswith("Deepseek"):
            continue
        with TemporaryDirectory() as tmp:
            results.append(compare(Path(tmp), family, variant, i + 8103, compressed=args.latent_cache,
                                   parallel=args.parallel))
    print(f"{len(results)} local checkpoints, {sum(r[0] for r in results)} beams, "
          f"{sum(r[1] for r in results)} EOS completions, max score error {max(r[2] for r in results):.8g}")


if __name__ == "__main__":
    main()
