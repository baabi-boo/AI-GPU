# SPDX-License-Identifier: Apache-2.0
"""Run actual RV64 paged attention from the decoder, with a CPU comparison."""

from concurrent.futures import ThreadPoolExecutor
from copy import copy, deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import os
import pickle

import numpy as np

from aigpu_serve import (Closed, Conflict, Decoder, Filters, ModelOptions, Request, ResourceLimit,
                         Sampling, StateError)
from aigpu_serve.native_attention import NativeAttention, NativeCost
from model_fixture import base, export


def require_error(kind, fn, *args):
    try:
        fn(*args)
    except kind:
        return
    raise AssertionError(f"expected {kind.__name__} from {fn.__name__}")


def generate(model, ids):
    greedy = Sampling(max_tokens=2, filters=Filters(temperature=0))
    with model.engine(pages=16, prefix_pages=4, audit=True) as engine:
        prompts = [Request("one", ids[:4], greedy), Request("two", ids[::-1], greedy)]
        results = engine.generate(prompts)
        repeat, = engine.generate(prompts[:1])
        if repeat.require_success().tokens != results[0].tokens or not repeat.usage.cached_tokens:
            raise AssertionError("expected repeatable generation and prefix reuse")
        return [r.require_success().tokens for r in results]


def test_decoder(backend, directory, data, dtype, ids, *, decode=False):
    options = ModelOptions(page_size=3, cache_dtype=dtype)
    export(directory, data)
    with Decoder.open(directory, options=options) as host:
        expected = host.logits(ids, chunk=4)
        answers = generate(host, ids) if decode else None
    seen = backend.calls
    with Decoder.open(directory, options=options, attention=backend) as model:
        actual = model.logits(ids, chunk=4)
        if backend.calls - seen != model.config.layers * ((len(ids) + 3) // 4):
            raise AssertionError("missing native calls")
        for stats in model.last_stats:
            cost = stats.attention["score"]
            if not isinstance(cost, NativeCost) or min(cost.device_bytes, cost.transfer_bytes) <= 0:
                raise AssertionError("missing attention receipt")
            window = model.config.windows[stats.index]
            if window and cost.keys != min(len(ids), window + cost.queries - 1):
                raise AssertionError("unexpected local key range")
        np.testing.assert_allclose(actual, expected, atol=3e-6, rtol=3e-5)
        np.testing.assert_array_equal(actual.argmax(axis=1), expected.argmax(axis=1))
        if decode and generate(model, ids) != answers:
            raise AssertionError("generation differs from host")
    print(data["model_type"], dtype, "max logit error", float(np.max(abs(expected - actual))),
          "native calls", backend.calls - seen, "greedy", answers, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", type=Path)
    parser.add_argument("module", type=Path)
    args = parser.parse_args()
    if os.environ.get("VORTEX_DRIVER") != "simx":
        parser.error("set VORTEX_DRIVER=simx")
    ids = (1, 10, 4, 12, 15, 3)
    with NativeAttention(args.library, args.module, partitions=3) as backend, TemporaryDirectory() as tmp:
        root = Path(tmp)
        require_error(TypeError, copy, backend)
        require_error(TypeError, deepcopy, backend)
        require_error(TypeError, pickle.dumps, backend)
        require_error(Conflict, NativeAttention, args.library, args.module)
        with ThreadPoolExecutor(1) as pool:
            require_error(StateError, pool.submit(backend.close).result)
        test_decoder(backend, root / "llama", base(), "f32", ids, decode=True)
        qwen = base("qwen2", use_sliding_window=True, sliding_window=3)
        test_decoder(backend, root / "qwen", qwen, "i8", ids)
        test_decoder(backend, root / "moe", base("deepseek_v3"), "bf16", ids)
        counts = backend.calls
        with Decoder.open(root / "llama", attention=backend) as model:
            for name in ("host_bytes", "device_bytes"):
                previous = getattr(backend, name)
                setattr(backend, name, 1)
                require_error(ResourceLimit, model.logits, ids)
                setattr(backend, name, previous)
            if counts != backend.calls:
                raise AssertionError("budget rejection should precede all native calls")
        print("completed", counts, "transferred", backend.transferred,
              "peak device", backend.peak_device)
    backend.close()
    require_error(Closed, backend.requirements, None)


if __name__ == "__main__":
    main()
