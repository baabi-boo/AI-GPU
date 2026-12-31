# SPDX-License-Identifier: Apache-2.0
"""Check beam parent selection and scores with real paged RV64 attention."""

import argparse
import os
from pathlib import Path

import numpy as np

from aigpu_serve import Decoder, ModelConfig, ModelOptions, Request, Sampling
from aigpu_serve.beam import BeamOptions, beam_search
from aigpu_serve.native_latent import NativeLatentAttention

from model_fixture import arrays, base


def evaluate(attention, family):
    config = ModelConfig.from_dict(base(family, num_hidden_layers=1, first_k_dense_replace=0))
    options = ModelOptions(page_size=2, latent_cache=config.latent is not None)
    data = arrays(config)
    request = Request("native", (1, 4, 6, 5, 8), Sampling(max_tokens=4, top_logprobs=4))
    policy = BeamOptions(width=3, results=3, prefill_chunk=3, decode_batch=2, audit=True)
    with Decoder.from_arrays(config, data, options=options) as host:
        expected = beam_search(host, request, policy)
    start = attention.calls
    with Decoder.from_arrays(config, data, options=options, attention=attention) as native:
        actual = beam_search(native, request, policy)
    launched = attention.calls - start
    # Two prompt chunks and three steps with three live paths apiece.
    # A packed forward invokes one native operation per sequence.
    if launched != 11 or actual.usage.calls != 8 or actual.usage.forwarded_tokens != 14:
        raise AssertionError((launched, actual.usage))
    if actual.usage != expected.usage or not actual.usage.copied_pages:
        raise AssertionError((actual.usage, expected.usage))
    errors = []
    for item, gold in zip(actual.items, expected.items, strict=True):
        if (item.tokens, item.parents) != (gold.tokens, gold.parents):
            raise AssertionError((item, gold))
        left = np.array([item.score] + [choice.logprob for choice in item.choices])
        right = np.array([gold.score] + [choice.logprob for choice in gold.choices])
        np.testing.assert_allclose(left, right, rtol=4e-5, atol=4e-6)
        errors.append(float(np.max(np.abs(left - right))))
    print(family, launched, "native calls, peak pages", actual.usage.peak_pages,
          "copied", actual.usage.copied_pages, "max score or logprob error", max(errors),
          "paths", [item.ids for item in actual.items], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", type=Path)
    parser.add_argument("module", type=Path)
    args = parser.parse_args()
    if os.environ.get("VORTEX_DRIVER") != "simx":
        parser.error("set VORTEX_DRIVER=simx")
    with NativeLatentAttention(args.library, args.module, partitions=2) as attention:
        for family in ("llama", "deepseek_v2"):
            evaluate(attention, family)


if __name__ == "__main__":
    main()
