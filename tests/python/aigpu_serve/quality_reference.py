# SPDX-License-Identifier: Apache-2.0
"""Compare held-out quality with eager PyTorch and independent GPTQ v2 decoding."""

import argparse
from contextlib import ExitStack
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from aigpu_serve import Decoder, Storage
from aigpu_serve.native_attention import NativeAttention
from aigpu_serve.quality import CompareOptions, compare
from aigpu_serve.quantize import Conversion, Recipe, calibrate, convert

from calibration_reference import DOCS


HOLDOUT = ((1, 4, 1, 5, 7, 8, 9), (1, 23, 24, 17, 4, 20), (1, 14, 7, 6, 13, 3, 4, 1))


def unpack(torch, values, width):
    rows = []
    for row in values.tolist():
        bits = sum((word & 0xffffffff) << (32 * i) for i, word in enumerate(row))
        if bits >> (3 * width):
            raise AssertionError("nonzero packed tail")
        rows.append([(bits >> (3 * i)) & 7 for i in range(width)])
    return torch.tensor(rows)


def restore(torch, model, packed):
    from safetensors.torch import load_file

    data = {}
    for part in packed.glob("*.safetensors"):
        data.update(load_file(str(part)))
    count = 0
    state = {}
    for name, param in model.state_dict().items():
        if name in data:
            state[name] = data.pop(name)
        else:
            outputs, inputs = param.shape
            key = name.removesuffix("weight")
            codes = unpack(torch, data.pop(key + "qweight").T, inputs)
            offsets = unpack(torch, data.pop(key + "qzeros"), outputs)
            scale = data.pop(key + "scales").float()
            index = data.pop(key + "g_idx").long()
            state[name] = (codes - offsets[index].T).float() * scale[index].T
            count += 1
    if data or count == 0:
        raise AssertionError((list(data), count))
    candidate = deepcopy(model)
    candidate.load_state_dict(state, strict=True)
    return candidate.eval(), count


def measurements(torch, reference, candidate):
    def run(model):
        with torch.inference_mode():
            return torch.cat([model(torch.tensor([ids[:-1]]), use_cache=False).logits[0]
                              for ids in HOLDOUT], dim=0).double()

    a = run(reference)
    b = run(candidate)
    logp, logq = a.log_softmax(-1), b.log_softmax(-1)
    p, q = logp.exp(), logq.exp()
    logs = ((p + q) * .5).log()
    expected = torch.tensor([token for seq in HOLDOUT for token in seq[1:]])
    i = torch.arange(len(expected))
    reference_top = a.argsort(dim=-1, descending=True, stable=True)[:, :5]
    candidate_top = b.argsort(dim=-1, descending=True, stable=True)[:, :5]
    common = (reference_top.unsqueeze(-1) == candidate_top.unsqueeze(1)).any(-1)
    return {
        "mean_kl": (p * (logp - logq)).sum(-1).mean().item(),
        "reverse_kl": (q * (logq - logp)).sum(-1).mean().item(),
        "mean_js": .5 * (p * (logp - logs) + q * (logq - logs)).sum(-1).mean().item(),
        "mean_variation": .5 * (p - q).abs().sum(-1).mean().item(),
        "mean_nll_delta": (logp[i, expected] - logq[i, expected]).mean().item(),
        "logit_rms": (a - b).square().mean().sqrt().item(),
        "logit_max": (a - b).abs().max().item(),
        "greedy_agreement": (a.argmax(-1) == b.argmax(-1)).double().mean().item(),
        "top_overlap": common.double().mean().item(),
    }


def run_case(torch, transformers, family, options, device):
    cfg = getattr(transformers, family + "Config")(
        vocab_size=32, hidden_size=32, intermediate_size=48, num_hidden_layers=2,
        num_attention_heads=4, num_key_value_heads=2, max_position_embeddings=48,
        bos_token_id=1, eos_token_id=2, tie_word_embeddings=False, **options)
    cfg._attn_implementation = "eager"
    torch.manual_seed(271)
    model = getattr(transformers, family + "ForCausalLM")(cfg).eval()
    with TemporaryDirectory() as directory:
        path = Path(directory) / "source"
        output = Path(directory) / "candidate"
        model.save_pretrained(path, safe_serialization=True, max_shard_size="12KB")
        storage = Storage(chunk_bytes=4096, cache_bytes=256 << 10)
        profile = calibrate(path, DOCS, storage=storage)
        result = convert(path, output, Recipe(bits=3, group_size=8, reorder=True, clip_steps=1),
                         storage=storage, calibration=profile, options=Conversion(max_shard_bytes=12288))
        restored, count = restore(torch, model, output)
        expected = measurements(torch, model, restored)
        if count != len(result.reports):
            raise AssertionError((len(result.reports), count))
        before = 0 if device is None else device.calls
        with Decoder.open(path, storage=storage) as dense, \
                Decoder.open(output, storage=storage, attention=device) as packed:
            report = compare(dense, packed, HOLDOUT, options=CompareOptions(top=5, chunk=4))
        delta = 0 if device is None else device.calls - before
        if device is not None and delta != 12:
            raise AssertionError(f"expected 12 attention launches, saw {delta}")
        observed = report.summary.describe()
        for key, value in expected.items():
            if key in ("greedy_agreement", "top_overlap"):
                if observed[key] != value:
                    raise AssertionError((key, observed[key], value))
            else:
                np.testing.assert_allclose(observed[key], value, atol=1.e-6, rtol=1.e-5, err_msg=key)
        print(family, "projections", count, "targets", report.summary.count, "native", delta,
              "max metric error", max(abs(observed[key] - value) for key, value in expected.items()),
              "KL", observed["mean_kl"], "agreement", observed["greedy_agreement"],
              "delta NLL", observed["mean_nll_delta"])


def main():
    import torch
    import transformers

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simx", type=Path, nargs=2, metavar=("LIBRARY", "MODULE"))
    args = parser.parse_args()
    print("PyTorch", torch.__version__, "Transformers", transformers.__version__)
    torch.set_num_threads(1)
    with ExitStack() as stack:
        device = None
        if args.simx:
            if os.environ.get("VORTEX_DRIVER") != "simx":
                raise RuntimeError("set VORTEX_DRIVER=simx")
            device = stack.enter_context(NativeAttention(*args.simx, partitions=2))
        run_case(torch, transformers, "Llama", {"attention_bias": True, "mlp_bias": True}, device)
        run_case(torch, transformers, "Qwen2", {"rope_theta": 1000000.}, device)
        run_case(torch, transformers, "Qwen2Moe", dict(num_experts=4, num_experts_per_tok=2,
                 moe_intermediate_size=16, shared_expert_intermediate_size=16, decoder_sparse_step=2), device)


if __name__ == "__main__":
    main()
