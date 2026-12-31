# SPDX-License-Identifier: Apache-2.0
"""Compare expanded and compressed cache paths on one B2 SimX device."""

import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from aigpu_serve import Decoder, InvalidModel, ModelOptions, ResourceLimit, Storage
from aigpu_serve.latent import LatentStorage
from aigpu_serve.native_latent import LatentDeviceCost, NativeLatentAttention
from model_fixture import base, export
from native_simx import generate, require_error


def run_case(backend, directory, data, dtype, ids, decode):
    export(directory, data, precision="F32")
    options = ModelOptions(page_size=3, latent_cache=True, cache_dtype=dtype)
    # Force the projection matrix to span several checkpoint reads.
    storage = Storage(chunk_bytes=128)
    with Decoder.open(directory, options=options, storage=storage) as model:
        expected = model.logits(ids, chunk=4)
        if decode:
            answers = generate(model, ids)
    if dtype == "f32":
        with Decoder.open(directory, storage=storage) as expanded:
            full = expanded.logits(ids)
            np.testing.assert_allclose(expected, full, atol=3e-6, rtol=3e-5)
    seen = backend.calls
    with Decoder.open(directory, options=options, storage=storage, attention=backend) as model:
        got = model.logits(ids, chunk=4)
        np.testing.assert_allclose(got, expected, atol=4e-6, rtol=4e-5)
        np.testing.assert_array_equal(got.argmax(axis=1), expected.argmax(axis=1))
        if backend.calls - seen != model.config.layers * ((len(ids) + 3) // 4):
            raise AssertionError("wrong number of compressed calls")
        for stats in model.last_stats:
            report = stats.attention["score"]
            if not isinstance(report, LatentDeviceCost) or report.projection_bytes <= 0:
                raise AssertionError("missing compressed device report")
        if decode and generate(model, ids) != answers:
            raise AssertionError("mismatched generation with compressed cache")
        budget = LatentStorage.measure(model.config, len(ids), page_size=options.page_size, dtype=dtype)
        print(data["model_type"], dtype, "max logit error", float(np.max(abs(got - expected))),
              "calls", backend.calls - seen, "storage", budget.as_record(), flush=True)
        for name in ("host_bytes", "device_bytes"):
            previous = getattr(backend, name)
            setattr(backend, name, 1)
            before = backend.calls
            require_error(ResourceLimit, model.logits, ids)
            if backend.calls != before:
                raise AssertionError("launch attempted over budget")
            setattr(backend, name, previous)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", type=Path)
    parser.add_argument("module", type=Path)
    parser.add_argument("--expanded-only-library", type=Path)
    args = parser.parse_args()
    if os.environ.get("VORTEX_DRIVER") != "simx":
        parser.error("set VORTEX_DRIVER=simx")
    if args.expanded_only_library:
        require_error(InvalidModel, NativeLatentAttention, args.expanded_only_library, args.module)
    ids = (1, 10, 4, 12, 15, 3)
    with NativeLatentAttention(args.library, args.module, partitions=2) as backend, TemporaryDirectory() as tmp:
        root = Path(tmp)
        run_case(backend, root / "v2", base("deepseek_v2", q_lora_rank=None, kv_lora_rank=5),
                 "f32", ids, True)
        run_case(backend, root / "v3", base("deepseek_v3", use_sliding_window=True,
                                           sliding_window=3, attn_logit_softcapping=2),
                 "bf16", ids, False)
        print("completed", backend.calls, "transferred", backend.transferred, "peak device", backend.peak_device)


if __name__ == "__main__":
    main()
