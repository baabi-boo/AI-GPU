# SPDX-License-Identifier: Apache-2.0
"""Optional local Transformers comparison. No remote checkpoints or custom model code."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile

import numpy as np

from aigpu_serve.distribution import Filters
from aigpu_serve.model import Decoder, ModelOptions
from aigpu_serve.parameters import Storage
from aigpu_serve.requests import Request
from aigpu_serve.sampling import Sampling
from aigpu_serve.scheduler import Limits


def variants():
    yield "Llama", {}
    yield "Llama", {"tie_word_embeddings": True, "attention_bias": True, "mlp_bias": True,
                    "rope_theta": 500000.,
                    "rope_scaling": {"rope_type": "llama3", "factor": 8., "low_freq_factor": 1.,
                                     "high_freq_factor": 4., "original_max_position_embeddings": 16}}
    yield "Qwen2", {"rope_theta": 1000000.}
    yield "Qwen2", {"use_sliding_window": True, "sliding_window": 4, "max_window_layers": 1}
    yield "Qwen2Moe", {"num_experts": 4, "num_experts_per_tok": 2, "moe_intermediate_size": 12,
                      "shared_expert_intermediate_size": 12, "decoder_sparse_step": 2}
    latent = {"num_key_value_heads": 4, "n_routed_experts": 4, "n_shared_experts": 1,
              "num_experts_per_tok": 2, "moe_intermediate_size": 12, "first_k_dense_replace": 1,
              "n_group": 2, "topk_group": 1, "q_lora_rank": 8, "kv_lora_rank": 8,
              "qk_nope_head_dim": 4, "qk_rope_head_dim": 4, "v_head_dim": 6}
    yield "DeepseekV2", latent
    yield "DeepseekV2", {**latent, "topk_method": "group_limited_greedy",
                         "q_lora_rank": None, "routed_scaling_factor": 1.5}
    yield "DeepseekV3", latent
    yield "DeepseekV3", {**latent, "rope_interleave": False, "attention_bias": True}


def compare(folder, family, variant, *, seed, torch, transformers, length=11, latent_cache=False,
            parallel=False, host_experts=None):
    kwargs = dict(vocab_size=43, hidden_size=32, intermediate_size=24, num_hidden_layers=2,
                  num_attention_heads=4, num_key_value_heads=2, max_position_embeddings=48,
                  bos_token_id=1, eos_token_id=2, tie_word_embeddings=False)
    kwargs.update(variant)
    cfg = getattr(transformers, family + "Config")(**kwargs)
    cfg._attn_implementation = "eager"
    torch.manual_seed(seed)
    model = getattr(transformers, family + "ForCausalLM")(cfg).eval()
    model.save_pretrained(folder, safe_serialization=True, max_shard_size="12KB")
    ids = torch.randint(0, cfg.vocab_size, (1, length), generator=torch.Generator().manual_seed(seed + 1))
    prompt = tuple(ids[0].tolist())
    with torch.inference_mode():
        target = model(ids, use_cache=False).logits[0].cpu().numpy()
        generated = []
        running = ids
        for _ in range(5):
            step = model(running, use_cache=False).logits[0, -1].argmax()
            generated.append(int(step))
            running = torch.cat([running, step.reshape(1, 1)], dim=1)
    storage = Storage(chunk_bytes=768, cache_bytes=384 * 1024)
    opts = ModelOptions(page_size=3, query_tile=2, attention_splits=2, expert_chunk=3,
                        latent_cache=latent_cache)
    if parallel:
        from aigpu_serve.parallel import Mesh, ParallelDecoder, ParallelOptions, Transport
        mesh = Mesh(3, 2 if family.startswith("Deepseek") or family == "Qwen2Moe" else 1, 2)
        config = ParallelOptions(mesh=mesh, microbatches=2,
                                 transport=Transport(check_replicas=True, verify_plans=True))
        source = ParallelDecoder.open(folder, options=opts, storage=storage, pages=24, parallel=config)
    elif host_experts:
        from aigpu_serve.moe import ExpertDecoder, ExpertOptions
        config = ExpertOptions(library=host_experts, cache_bytes=1 << 20, alignment=4, workers=3)
        source = ExpertDecoder.open(folder, options=opts, storage=storage, experts=config)
    else:
        source = Decoder.open(folder, options=opts, storage=storage)
    with source as decoder:
        errors = {}
        for chunk in (length, 4, 1):
            value = decoder.logits(prompt, chunk=chunk)
            errors[str(chunk)] = float(np.max(np.abs(value - target)))
            np.testing.assert_allclose(value, target, atol=2.e-6, rtol=3.e-5,
                                       err_msg=f"{family}, chunk {chunk}")
        sampling = Sampling(max_tokens=5, filters=Filters(temperature=0))
        limits = Limits(token_budget=6, prefill_chunk=4, speculation=2)
        with decoder.engine(pages=24, prefix_pages=5, limits=limits, audit=True) as engine:
            a, b = engine.generate((Request("main", prompt, sampling),
                                    Request("other", prompt[::-1], sampling)))
            repeat, = engine.generate([Request("repeat", prompt, sampling)])
            for actual in (a, b, repeat):
                actual.require_success()
            if tuple(generated) != a.tokens or repeat.tokens != a.tokens or repeat.usage.cached_tokens < 3:
                raise AssertionError((family, generated, a.tokens, repeat.tokens, repeat.usage))
        decoder.weights.audit(scan=True)
        metadata = {}
        if parallel:
            report = decoder.counters()["communication"]
            operations = report["operations"]
            if not {"all_reduce", "all_gather", "send_receive"} <= operations.keys():
                raise AssertionError(report)
            if mesh.expert > 1 and not operations.get("all_to_all"):
                raise AssertionError("expert exchange missing")
            metadata = {"logical_ranks": mesh.size, "collectives": operations,
                        "payload_bytes": report["totals"]["payload_bytes"]}
        if host_experts:
            report = decoder.audit_experts()
            stats = report["native"]
            if not stats["calls"] or stats["failures"] or stats["dropped"] or not report["packing"]["hits"]:
                raise AssertionError(report)
            metadata = {"expert_calls": stats["calls"], "expert_requests": stats["requests"],
                        "peak_host": stats["peak_host_bytes"]}
        return {"model": family, "seed": seed, "max_abs": errors, "tokens": generated,
                "latent_cache": latent_cache, **metadata,
                "shards": len(decoder.weights.shards), "parameters": decoder.weights.manifest.parameters}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--family", action="append")
    parser.add_argument("--seed", type=int, default=1234)
    parser.add_argument("--latent-cache", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--parallel", action="store_true")
    mode.add_argument("--host-experts", type=Path)
    args = parser.parse_args()
    import torch
    import transformers
    torch.set_num_threads(1)
    print(json.dumps({"torch": torch.__version__, "transformers": transformers.__version__}), flush=True)
    tested = 0
    for index, (family, item) in enumerate(variants()):
        if args.family and family not in args.family:
            continue
        if args.latent_cache and not family.startswith("Deepseek"):
            continue
        if args.host_experts and family not in ("DeepseekV2", "DeepseekV3", "Qwen2Moe"):
            continue
        with tempfile.TemporaryDirectory() as folder:
            result = compare(Path(folder), family, item, seed=args.seed + index,
                             torch=torch, transformers=transformers, latent_cache=args.latent_cache,
                             parallel=args.parallel, host_experts=args.host_experts)
            print(json.dumps(result), flush=True)
        tested += 1
    if not tested:
        parser.error("no families matched")
    print(f"matched {tested} locally initialized decoder checkpoints")


if __name__ == "__main__":
    main()
