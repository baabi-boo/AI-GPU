# SPDX-License-Identifier: Apache-2.0
"""Optional mixed attention and expert comparison with an actual RV64 image."""

import argparse
from dataclasses import replace
import json
from pathlib import Path
import tempfile

import numpy as np

from aigpu_serve import Decoder, ModelOptions, Storage
from aigpu_serve.errors import Closed, ResourceLimit
from aigpu_serve.moe import ExpertDecoder, ExpertOptions, Gate, NativeExperts, Network, Operation
from aigpu_serve.native_attention import NativeAttention
from aigpu_serve.native_latent import NativeLatentAttention
from model_fixture import base, export


def raw(library, session):
    rng = np.random.default_rng(412)
    gate = Gate(4, 2, 2, 1, "sigmoid", "corrected_pair", "accepted", "choice", 1, 3, 1.5)
    net = Network(gate, 3, 5, 4, "gelu_tanh", 1.5, True)
    op = Operation(net, 5, residual=True, mask=True)
    data = {key: rng.normal(size=shape).astype("f") for key, shape in op.inputs().items()}
    data["enabled"] = np.array([1, 0, 1, 1, 1], "B")
    with NativeExperts(library=library) as host:
        expected = host.execute(op, **data)
    with NativeExperts(session=session) as device:
        plan = device.requirements(op)
        with NativeExperts(session=session, device_bytes=plan.device_bytes-1) as small:
            try:
                small.execute(op, **data)
            except ResourceLimit:
                pass
            else:
                raise AssertionError("device limit was ignored")
        result = device.execute(op, **data)
        np.testing.assert_array_equal(result.indices, expected.indices)
        np.testing.assert_array_equal(result.counts, expected.counts)
        np.testing.assert_allclose(result.weights, expected.weights, rtol=2.e-5, atol=1.e-6)
        np.testing.assert_allclose(result.y, expected.y, rtol=2.e-5, atol=1.e-6)
        if result.load != expected.load or result.load.dropped < 1 or result.load.disabled != 1:
            raise AssertionError(result.load)
        print(json.dumps({"raw": result.summary(), "totals": device.snapshot()}), flush=True)


def compare(library, module, family, root, blocks):
    latent = family.startswith("deepseek")
    cls = NativeLatentAttention if latent else NativeAttention
    opts = ModelOptions(page_size=2, latent_cache=latent, expert_chunk=4)
    settings = ExpertOptions(alignment=2)
    storage = Storage(chunk_bytes=128, cache_bytes=256)
    overrides = dict(first_k_dense_replace=0) if latent else dict(decoder_sparse_step=1)
    fixture = base(family, num_hidden_layers=1, **overrides)
    export(root, fixture, precision="BF16")
    ids = (1, 4, 6, 7, 3)
    with Decoder.open(root, options=opts, storage=storage) as oracle:
        target = oracle.logits(ids, chunk=4)
        counts = oracle.last_stats[0].experts.counts
    with cls(library, module, max_blocks=blocks, partitions=2) as session:
        if family == "qwen2_moe":
            raw(library, session)
        backend = NativeExperts(session=session)
        with ExpertDecoder.open(root, options=opts, storage=storage, experts=settings,
                                attention=session) as decoder:
            actual = decoder.logits(ids, chunk=4)
            report = decoder.audit_experts()
            if report["native"]["calls"] != 2 or session.calls != 2:
                raise AssertionError((report, session.calls))
            if decoder.last_stats[0].experts.counts != counts:
                raise AssertionError("different final router choices")
            if report["packing"]["hits"] != 1 or report["native"]["peak_device_bytes"] <= 0:
                raise AssertionError(report)
            np.testing.assert_allclose(actual, target, atol=2.e-6, rtol=3.e-5)
            print(json.dumps({"model": family, "max_abs": float(np.max(np.abs(actual-target))),
                              "attention_calls": session.calls,
                              "attention_peak": session.peak_device, "experts": report}), flush=True)
        if session.closed:
            raise AssertionError("borrowed session closed with decoder")
    try:
        backend.requirements(replace(decoder.tile.operation, tokens=1))
    except Closed:
        pass
    else:
        raise AssertionError("closed device accepted expert request")
    finally:
        backend.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("library", type=Path)
    parser.add_argument("module", type=Path)
    parser.add_argument("--blocks", type=int, default=4)
    parser.add_argument("--family", action="append", choices=("qwen2_moe", "deepseek_v2", "deepseek_v3"))
    args = parser.parse_args()
    for family in args.family or ("qwen2_moe", "deepseek_v2", "deepseek_v3"):
        with tempfile.TemporaryDirectory() as d:
            compare(args.library, args.module, family, Path(d)/"model", args.blocks)


if __name__ == "__main__":
    main()
