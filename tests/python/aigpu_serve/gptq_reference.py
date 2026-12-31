# SPDX-License-Identifier: Apache-2.0
"""Decode independent PyTorch GPTQ word streams and replay attention in RV64 SimX."""

import argparse
from itertools import product
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from aigpu_serve import Decoder, Filters, ModelConfig, ModelOptions, Request, Sampling, Storage
from aigpu_serve.native_latent import NativeLatentAttention
from aigpu_serve.parameters import SafeWeights

from packed_fixture import data_for, tensor, write


def torch_import(library):
    import torch
    from aigpu_torch.kernels import Session
    from aigpu_torch.weights import GPTQ

    torch.set_num_threads(1)
    rng = torch.Generator().manual_seed(71)
    prefix = "model.layers.0.self_attn.q_proj."
    key = prefix + "weight"
    cases = values = 0
    with Session(library) as session, TemporaryDirectory() as root:
        for bits, legacy, indexed in product((2, 3, 4, 8), (False, True), (False, True)):
            data, parts, dense = data_for(bits=bits, legacy=legacy, group=7, index=indexed, only={key},
                                          hidden_size=36, intermediate_size=47)
            n, k = dense[key].shape
            spec = GPTQ(n, k, 7, bits, legacy)
            codes = torch.randint(0, 1 << bits, (n, k), generator=rng)
            zero = torch.randint(int(legacy), 1 << bits, spec.scales, generator=rng)
            scales = torch.rand(spec.scales, generator=rng) + .01
            index = torch.arange(k) // 7
            if indexed:
                index = index[torch.randperm(k, generator=rng)]
            encoded = spec.encode(codes, zero, scales, group_index=index if indexed else None, prefix=prefix)
            image = spec.from_state_dict(session, encoded, prefix=prefix)
            expected = image.unpack(session)
            torch.testing.assert_close(expected, (codes - zero[index].T) * scales[index].T, rtol=0, atol=0)
            for name, value in encoded.items():
                kind = torch.float32 if name.endswith("scales") else torch.int32
                parts[name] = tensor(value.to(kind).numpy())
            path = Path(root) / f"case-{cases}"
            write(path, data, parts, shard=16384)
            with SafeWeights.open(path, storage=Storage(chunk_bytes=196)) as source:
                restored = np.concatenate([tile for _, tile in source.tiles(key)])
            np.testing.assert_array_equal(restored, expected.numpy())
            if not np.array_equal(restored.view(np.uint32), expected.numpy().view(np.uint32)):
                raise AssertionError("packed projection differs at bit level")
            cases += 1
            values += restored.size
    print(f"PyTorch {torch.__version__} C++ GPTQ import: {cases} cases, {values} exact FP32 values")


def native(library, module):
    if os.environ.get("VORTEX_DRIVER") != "simx":
        raise RuntimeError("set VORTEX_DRIVER=simx")
    with NativeLatentAttention(library, module, partitions=2) as attention, TemporaryDirectory() as folder:
        for family in ("llama", "deepseek_v2"):
            raw, packed, dense = data_for(family, num_hidden_layers=1, first_k_dense_replace=0,
                                          group=5, bits=3, legacy=True, index=True)
            cfg = ModelConfig.from_dict(raw)
            opts = ModelOptions(page_size=2, latent_cache=cfg.latent is not None)
            path = Path(folder) / family
            write(path, raw, packed)
            job = Request("prompt", (1, 4, 6, 8, 3), Sampling(max_tokens=3, top_logprobs=2,
                          filters=Filters(temperature=0)))
            with Decoder.from_arrays(cfg, dense, options=opts) as host, host.engine(pages=8) as first:
                expected, = first.generate([job])
                expected.require_success()
            before = attention.calls
            with Decoder.open(path, options=opts, attention=attention) as decoder, \
                    decoder.engine(pages=8, audit=True) as engine:
                actual, = engine.generate([job])
                actual.require_success()
                layers = len(decoder.weights.packed_names)
                stats = decoder.weights.stats()
            count = attention.calls - before
            if not (layers and count == actual.usage.completion_tokens and actual.tokens == expected.tokens):
                raise AssertionError((layers, count, expected.tokens, actual.tokens))
            left = np.array([c.logprob for c in actual.choices])
            right = np.array([c.logprob for c in expected.choices])
            np.testing.assert_allclose(left, right, rtol=4e-5, atol=4e-6)
            print(family, "projections", layers, "encoded", stats.encoded_bytes, "native calls", count,
                  "max logprob error", float(np.max(np.abs(left-right))), "tokens", list(actual.tokens))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", type=Path)
    parser.add_argument("module", type=Path, nargs="?")
    args = parser.parse_args()
    if args.module is None:
        torch_import(args.library)
    else:
        native(args.library, args.module)


if __name__ == "__main__":
    main()
