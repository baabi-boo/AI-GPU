# SPDX-License-Identifier: Apache-2.0
"""Mixed adapters through native RV64 paged and compressed attention."""

import argparse
import os
from pathlib import Path

import numpy as np

from aigpu_serve import Decoder, Filters, Limits, ModelConfig, ModelOptions, Request, Sampling
from aigpu_serve.adapters import AdapterBank, Reference, Selection
from aigpu_serve.native_latent import NativeLatentAttention

from adapter_fixture import make_adapter, merged
from model_fixture import arrays, base


def evaluate(backend, family):
    config = ModelConfig.from_dict(base(family, num_hidden_layers=1, first_k_dense_replace=0))
    options = ModelOptions(page_size=2, latent_cache=config.latent is not None)
    data = arrays(config)
    a, b = (make_adapter(config, seed=i, strength=.4) for i in (842, 394))
    mix = Selection((Reference("a", .75), Reference("b", -.25)))
    cases = (("base", None, ()), ("first", "a", ((a, 1.),)),
             ("joint", mix, ((a, .75), (b, -.25))))
    ids = (1, 4, 2, 5, 8)
    policy = Sampling(max_tokens=2, filters=Filters(temperature=0.))
    limits = Limits(prefill_chunk=16, max_batch=4)
    expected = []
    for name, _, terms in cases:
        with Decoder.from_arrays(config, merged(data, terms), options=options) as solo:
            with solo.engine(pages=8, limits=limits) as engine:
                (result,) = engine.generate([Request(name, ids, policy)])
                expected.append(result.require_success())
    if len({r.tokens for r in expected}) != len(cases):
        raise AssertionError("fixture must distinguish base, first adapter and blended predictions")
    calls = backend.calls
    with AdapterBank(config) as bank:
        bank.publish("a", a)
        bank.publish("b", b)
        with Decoder.from_arrays(config, data, options=options, attention=backend) as model:
            with model.engine(pages=16, prefix_pages=8, limits=limits, adapters=bank, audit=True) as engine:
                requests = [Request(name, ids, policy, adapter=selection) for name, selection, _ in cases]
                actual = engine.generate(requests)
                work = engine.snapshot()["adapters"]["work"]
                if work["rows"] != 12 or model.calls != 2:
                    raise AssertionError("expected two packed forwards and twelve adapted rows")
                if options.latent_cache and work["latent_slices"] != 6:
                    raise AssertionError("adapted latent projection missing")
                if any(result.usage.cached_tokens for result in actual):
                    raise AssertionError("unexpected cross-adapter prefix reuse")
                repeat, = engine.generate([requests[-1]])
                if repeat.require_success().tokens != actual[-1].tokens or repeat.usage.cached_tokens != 4:
                    raise AssertionError("adapted prefix replay mismatch")
                if bank.snapshot().references:
                    raise AssertionError("leaked adapter references")
    launched = backend.calls - calls
    if launched != 8:
        raise AssertionError(f"missing native attention calls: {launched}")
    errors = []
    for result, reference in zip(actual, expected, strict=True):
        np.testing.assert_array_equal(result.require_success().tokens, reference.tokens)
        got = np.array([c.logprob for c in result.choices])
        correct = np.array([c.logprob for c in reference.choices])
        np.testing.assert_allclose(got, correct, atol=4e-6, rtol=4e-5)
        errors.append(float(np.max(np.abs(got - correct))))
    print(family, launched, "native calls, max log probability error", max(errors),
          "tokens", [r.tokens for r in actual], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", type=Path)
    parser.add_argument("module", type=Path)
    args = parser.parse_args()
    if os.environ.get("VORTEX_DRIVER") != "simx":
        parser.error("set VORTEX_DRIVER=simx")
    with NativeLatentAttention(args.library, args.module, partitions=2) as backend:
        for family in ("llama", "deepseek_v2"):
            evaluate(backend, family)


if __name__ == "__main__":
    main()
