# SPDX-License-Identifier: Apache-2.0
"""Explicit host library checks with an independent dense NumPy dispatch."""

from __future__ import annotations

import copy
from dataclasses import replace
import itertools
import json
import math
import os
from pathlib import Path
import pickle
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_serve import (Closed, Conflict, Decoder, InvalidModel, InvalidRequest, ModelConfig,
                         ModelOptions, NumericalError, ResourceLimit, Storage)
from aigpu_serve.deployment import Deployment, LocalCheckpoint, TextOptions
from aigpu_serve.moe import ExpertDecoder, ExpertOptions, Gate, NativeExperts, Network, Operation
from aigpu_serve.moe.shape import MAX_INDEX
from model_fixture import arrays, base, export


LIBRARY = os.environ["AIGPU_MOE_LIBRARY"]


def activation(values, name):
    if name == "silu":
        return values / (1. + np.exp(-values))
    if name == "relu":
        return np.maximum(values, 0)
    if name == "gelu":
        return values * .5 * (1. + np.vectorize(math.erf)(values/math.sqrt(2)))
    if name == "gelu_tanh":
        return values * .5 * (1. + np.tanh(math.sqrt(2/math.pi) * (values + .044715*values**3)))
    raise AssertionError(name)


def oracle(op, data):
    g = op.network.gate
    n = op.tokens
    enabled = data.get("enabled", np.ones(n, "B"))
    z = np.asarray(data["logits"], dtype="d")
    if g.scoring == "softmax":
        p = np.exp(z-z.max(1, keepdims=True))
        p /= p.sum(1, keepdims=True)
    else:
        p = 1 / (1 + np.exp(-z))
    ranks = p + data.get("correction", 0)
    grouped = ranks.reshape(n, g.groups, g.width)
    priority = np.sort(grouped, axis=2)[:, :, -(2 if g.correction else 1):].sum(axis=2)
    chosen = np.full((n, g.top), MAX_INDEX, "I")
    candidates = [[] for _ in range(g.experts)]
    for t in np.flatnonzero(enabled):
        groups = np.argsort(-priority[t], kind="stable")[:g.selected_groups]
        eligible = [e for e in range(g.experts) if e//g.width in groups]
        kept = sorted(eligible, key=lambda e: -ranks[t, e])[:g.top]
        chosen[t] = kept
        for k, e in enumerate(kept):
            candidates[e].append((t, k))
    values = np.zeros_like(chosen, dtype="d")
    counts = np.zeros(g.experts, "I")
    for e, bids in enumerate(candidates):
        if g.priority == "probability":
            bids.sort(key=lambda pair: -p[pair[0], e])
        if g.priority == "choice":
            bids.sort(key=lambda pair: pair[1])
        for t, k in bids[:g.capacity or None]:
            counts[e] += 1
            values[t, k] = p[t, e]
    for t in np.flatnonzero(enabled):
        if g.normalize == "selected":
            values[t] /= p[t, chosen[t]].sum()
        elif g.normalize == "accepted" and values[t].sum():
            values[t] /= values[t].sum()
    values *= g.scale
    results = np.zeros((n, op.network.outputs), "d")
    if op.residual:
        results[:] = data["residual"]
    for t, k in zip(*np.nonzero(values)):
        expert = chosen[t, k]

        def project(key, x):
            y = data[key][expert].astype("d") @ x
            if op.network.biases:
                y += data[key + "_bias"][expert]
            return y

        gate = project("gate", data["input"][t])
        up = project("up", data["input"][t])
        if op.network.clip:
            threshold = op.network.clip
            gate = np.clip(gate, -threshold, threshold)
            up = np.clip(up, -threshold, threshold)
        x = activation(gate, op.network.activation) * up
        results[t] += values[t, k] * project("down", x)
    return chosen, values, counts, results


def sample(op, seed):
    rng = np.random.default_rng(seed)
    values = {name: rng.normal(0., .5, size=shape).astype("f")[::-1] for name, shape in op.inputs().items()}
    if op.mask:
        values["enabled"] = rng.integers(0, 2, size=op.tokens, dtype="B")
    return values


class Native(unittest.TestCase):
    def setUp(self):
        self.api = self.enterContext(NativeExperts(library=LIBRARY, workers=3))

    def compare(self, op, data):
        expected = oracle(op, data)
        actual = self.api.execute(op, **data)
        np.testing.assert_array_equal(actual.indices, expected[0])
        np.testing.assert_allclose(actual.weights, expected[1], rtol=1.e-6, atol=1.e-7)
        np.testing.assert_array_equal(actual.counts, expected[2])
        np.testing.assert_allclose(actual.y, expected[3], rtol=3.e-5, atol=2.e-6)
        self.assertEqual(int(actual.counts.sum()), actual.load.accepted)
        self.assertFalse(actual.indices.flags.writeable)
        json.dumps(actual.summary())

    def test_routing_combinations(self):
        cases = itertools.product(("softmax", "sigmoid", "pair"), ("token", "probability", "choice"),
                                  ("off", "selected", "accepted"), (0, 2),
                                  ("silu", "relu", "gelu", "gelu_tanh"))
        for index, (score, priority, norm, capacity, act) in enumerate(cases):
            with self.subTest(case=index):
                g = Gate(9, 4, 3, 2, "sigmoid" if score == "pair" else score,
                         "corrected_pair" if score == "pair" else "maximum", norm, priority,
                         capacity, index%5 + 1, 1.3)
                net = Network(g, 5, 6, 7, act, .625 if index % 3 else 0., index%5 != 0)
                op = Operation(net, 8, index%3 != 0, index%7 != 0)
                self.compare(op, sample(op, index+121))
        self.assertEqual(self.api.snapshot()["calls"], 216)
        self.assertGreater(self.api.snapshot()["dropped"], 0)
        self.assertEqual(self.api.snapshot()["peak_device_bytes"], 0)

    def test_ties_and_disabled(self):
        op = Operation(Network(Gate(6, 2, 2, 1), 5, 3, 5), 4, True, True)
        data = sample(op, 45)
        data["enabled"][:] = 0
        self.compare(op, data)
        data["enabled"][:] = 1
        data["logits"][:] = 0
        self.compare(op, data)
        data["logits"][:, 1] = -200
        self.compare(op, data)

    def test_failure_isolation(self):
        op = Operation(Network(Gate(6, 1), 2, 3, 1), 4, True, True)
        data = sample(op, 13)
        plan = self.api.requirements(op)
        for limit in (op.host_bytes-1, plan.host_bytes-1):
            with NativeExperts(library=LIBRARY, host_bytes=limit) as small:
                with patch.object(np, "require", side_effect=AssertionError("premature staging")):
                    with self.assertRaises(ResourceLimit):
                        small.execute(op, **data)
        with self.assertRaises(InvalidRequest):
            self.api.execute(op, **data, correction=np.zeros(6, "f"))
        data["enabled"][1] = 3
        with self.assertRaises(InvalidRequest):
            self.api.execute(op, **data)
        data["enabled"][1] = 0
        data["gate"][0, 0, 0] = np.nan
        with self.assertRaises(NumericalError):
            self.api.execute(op, **data)
        data["gate"][0, 0, 0] = 0.
        self.compare(op, data)
        self.assertEqual(self.api.snapshot()["failures"], 3)

    def test_lifetime(self):
        op = Operation(Network(Gate(2, 1), 5, 3, 4), 3)
        errors = []

        def wrong_worker():
            for action in (self.api.close, lambda: self.api.requirements(op)):
                try:
                    action()
                except Conflict:
                    errors.append(True)

        worker = Thread(target=wrong_worker)
        worker.start()
        worker.join(5)
        self.assertEqual(errors, [True, True])
        for attempt in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(TypeError):
                attempt(self.api)
        with self.assertRaises(InvalidRequest):
            NativeExperts(library=LIBRARY, device_bytes=1)
        with self.assertRaises(InvalidModel):
            NativeExperts(library=__file__)
        self.api.close()
        with self.assertRaises(Closed):
            self.api.requirements(op)


class Integration(unittest.TestCase):
    def setUp(self):
        self.options = ExpertOptions(library=LIBRARY, cache_bytes=1 << 20, workers=2, alignment=3)
        self.root = Path(self.enterContext(TemporaryDirectory())) / "model"

    def test_variants(self):
        variants = (("qwen2_moe", dict(mlp_bias=True, hidden_act="gelu_new")),
                    ("deepseek_v2", dict(q_lora_rank=None, n_shared_experts=None)),
                    ("deepseek_v3", dict(mlp_bias=True, n_routed_experts=6, n_group=3, topk_group=2)))
        for name, args in variants:
            cfg = ModelConfig.from_dict(base(name, **args))
            data = arrays(cfg, seed=441)
            options = ModelOptions(expert_chunk=2, score_limit=128, page_size=3,
                                   latent_cache=cfg.latent is not None)
            storage = Storage(chunk_bytes=128, cache_bytes=128)
            with ExpertDecoder.from_arrays(cfg, data, options=options, experts=self.options,
                                           storage=storage) as native, Decoder.from_arrays(cfg, data) as ref:
                ids = (1, 3, 5, 1, 9, 7, 11, 3)
                np.testing.assert_allclose(native.logits(ids, chunk=5), ref.logits(ids, chunk=5),
                                           rtol=3.e-5, atol=1.e-6)
                self.assertEqual(native.audit_experts()["native"]["calls"], 5)
                self.assertEqual(native.last_stats[1].experts.counts, ref.last_stats[1].experts.counts)
            self.assertTrue(native.expert_backend.closed)
            self.assertEqual(native.packed.stats().resident_bytes, 0)

    def test_service_and_cli(self):
        export(self.root, base("qwen2_moe", vocab_size=260), max_shard_bytes=13000)
        target = LocalCheckpoint(self.root, experts=self.options)
        with self.assertRaises(InvalidRequest):
            with target.open(factory=Decoder):
                self.fail("decoder override ignored expert configuration")
        with Deployment(target, text=TextOptions(byte_offset=3)).serve() as service:
            body = {"prompt": "abc", "model": "aigpu", "temperature": 0., "max_tokens": 2}
            with service.start(body, chat=False) as call:
                self.assertGreater(call.response()["usage"]["completion_tokens"], 0)
        cmd = [sys.executable, "-B", "-W", "error", "-m", "aigpu_serve", "generate", str(self.root),
               "--ids", "1,3,7,4", "--max-tokens", "3", "--temperature", "0"]
        reference = json.loads(subprocess.check_output(cmd, timeout=120))
        opts = ["--host-experts", LIBRARY, "--expert-workers", "3", "--expert-chunk", "2",
                "--expert-cache", "1MiB", "--expert-staging", "1MiB", "--expert-alignment", "4"]
        output = json.loads(subprocess.check_output(cmd+opts, timeout=120))
        self.assertEqual(reference["tokens"], output["tokens"])
        self.assertEqual(output["experts"]["native"]["workers"], 3)
        self.assertGreater(output["experts"]["native"]["calls"], 0)
        self.assertEqual(output["experts"]["chunk"], 2)
        chunks = subprocess.check_output(cmd+opts+["--stream"], timeout=120).splitlines()
        self.assertEqual(json.loads(chunks[-1])["experts"]["native"]["backend"], "host")

    def test_missing_projections_and_incompatible_options(self):
        for name in ("qwen2_moe", "deepseek_v3"):
            cfg = ModelConfig.from_dict(base(name, mlp_bias=True))
            data = arrays(cfg)
            for key in (".experts.0.gate_proj.bias", ".experts.2.down_proj.bias"):
                missing = {k: v for k, v in data.items() if not k.endswith(key)}
                with self.assertRaises(InvalidModel):
                    ExpertDecoder.from_arrays(cfg, missing, experts=self.options)
            with self.assertRaises(ResourceLimit):
                ExpertDecoder.from_arrays(cfg, data, experts=replace(self.options, host_bytes=1))
        cfg = ModelConfig.from_dict(base("llama"))
        with self.assertRaises(InvalidModel):
            ExpertDecoder.from_arrays(cfg, arrays(cfg), experts=self.options)


if __name__ == "__main__":
    unittest.main()
