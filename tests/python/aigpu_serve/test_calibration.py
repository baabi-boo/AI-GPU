# SPDX-License-Identifier: Apache-2.0
"""Projection coverage, independent RMS inputs, corpus limits and binding to source data."""

from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_sdk.checkpoint import save_weights
from aigpu_sdk.weights import open_weights
from aigpu_serve import InvalidModel, InvalidRequest, ModelOptions, ResourceLimit, Storage
from aigpu_serve.quantize import (Conversion, Moments, Recipe, Sample, SamplingLimits, calibrate,
                                   convert, preview)

from model_fixture import base, export


QUERY = "model.layers.0.self_attn.q_proj.weight"
GATE = "model.layers.0.mlp.gate_proj.weight"
HEAD = "lm_head.weight"
DOCS = ((1, 2, 3, 4), (5, 6), (2, 3, 0, 4, 0, 4))


class ProjectionCalibration(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.root / "source"
        self.target = self.root / "output"
        self.config = base()
        _, self.dense = export(self.source, self.config)
        self.limits = SamplingLimits(chunk=2)
        self.recipe = Recipe(group_size=6, bits=3, reorder=True, clip_steps=1, refinements=1)

    def test_reference_rms_statistics(self):
        profile = calibrate(self.source, iter(DOCS), storage=Storage(chunk_bytes=64), limits=self.limits)
        self.assertEqual((profile.documents, profile.tokens), (3, 12))
        self.assertEqual(len(profile.observations), 15)
        self.assertEqual(profile.describe()["observed"], 15)
        self.assertEqual(profile.describe(detail=True)["statistics"][HEAD]["rows"], 12)
        self.assertTrue(all(item.rows == profile.tokens for _, item in profile.observations))
        ids = [token for doc in DOCS for token in doc]
        embedding = self.dense["model.embed_tokens.weight"][ids].astype(np.float64)
        scale = self.dense["model.layers.0.input_layernorm.weight"].astype(np.float64)
        normalized = embedding * scale / np.sqrt((embedding ** 2).mean(1, keepdims=True) + 1.e-5)
        query = profile.projections[QUERY]
        np.testing.assert_allclose(query.energy(), np.mean(normalized ** 2, axis=0), rtol=2.e-7)
        np.testing.assert_allclose(query.peak, np.max(np.abs(normalized), axis=0), rtol=2.e-7)
        with self.assertRaises(ValueError):
            query.squared.setflags(write=True)
        self.assertEqual(profile.bytes, sum(m.width * 16 for _, m in profile.observations))

    def test_merge_individual_documents(self):
        names = (QUERY, GATE, HEAD)
        full = calibrate(self.source, DOCS, names=names, limits=self.limits)
        pieces = [calibrate(self.source, (d,), names=names, limits=self.limits) for d in DOCS]
        combined = pieces[0].merge(pieces[1]).merge(pieces[2])
        self.assertEqual((combined.tokens, combined.documents), (full.tokens, full.documents))
        self.assertEqual(len(combined.samples), len(DOCS))
        for name in names:
            found, expected = combined.projections[name], full.projections[name]
            np.testing.assert_allclose(found.energy(), expected.energy(), rtol=1.e-14)
            np.testing.assert_array_equal(found.peak, expected.peak)
        repeated = combined.merge(combined)
        np.testing.assert_array_equal(repeated.projections[HEAD].energy(), combined.projections[HEAD].energy())
        self.assertEqual(repeated.documents, combined.documents * 2)
        different = calibrate(self.source, DOCS, names=names, limits=replace(self.limits, chunk=1))
        with self.assertRaisesRegex(InvalidRequest, "settings"):
            combined.merge(different)
        with self.assertRaisesRegex(InvalidRequest, "selection"):
            full.merge(calibrate(self.source, DOCS, names=[QUERY], limits=self.limits))

    def test_identity_survives_reshard_and_detects_replacement(self):
        selected = Conversion(only=(QUERY, GATE))
        profile = calibrate(self.source, DOCS, names=selected.only)
        other = self.root / "reshard"
        with open_weights(self.source) as source:
            save_weights(other, source, max_shard_bytes=32768)
        (other / "config.json").write_text(json.dumps(self.config, sort_keys=True))
        self.assertEqual(calibrate(other, DOCS, names=selected.only).model, profile.model)
        result = convert(other, self.target, self.recipe, options=selected, calibration=profile)
        self.assertTrue(all(r.calibrated for r in result.reports))
        result.verify()
        altered = self.root / "different"
        export(altered, self.config, seed=101)
        with self.assertRaisesRegex(InvalidModel, "differs"):
            convert(altered, self.root / "bad", self.recipe, options=selected, calibration=profile)
        self.assertFalse((self.root / "bad").exists())
        (other / "config.json").write_text(json.dumps({**self.config, "rms_norm_eps": 1.e-4}))
        with self.assertRaisesRegex(InvalidModel, "differs"):
            convert(other, self.root / "bad", self.recipe, options=selected, calibration=profile)

    def test_sparse_coverage_and_explicit_fallback(self):
        source = self.root / "experts"
        export(source, base("qwen2_moe"))
        profile = calibrate(source, [[1]])
        experts = [item for key, item in profile.observations if ".experts." in key]
        self.assertEqual(len(experts), 12)
        self.assertEqual(sum(item.rows for item in experts), 6)
        self.assertEqual(sum(item.seen for item in experts), 6)
        with self.assertRaisesRegex(InvalidRequest, "no nonzero"):
            convert(source, self.target, self.recipe, calibration=profile)
        self.assertFalse(self.target.exists())
        result = convert(source, self.target, self.recipe, calibration=profile, missing="uniform")
        self.assertEqual(sum(not item.calibrated for item in result.reports), 6)
        self.assertTrue(all(".experts." in r.name for r in result.reports if not r.calibrated))
        result.verify()

    def test_deepseek_projection_capture(self):
        source = self.root / "latent"
        export(source, base("deepseek_v2"))
        profile = calibrate(source, DOCS, limits=self.limits)
        for key in ("q_a_proj", "q_b_proj", "kv_a_proj_with_mqa", "kv_b_proj", "o_proj"):
            self.assertEqual(profile.projections[f"model.layers.0.self_attn.{key}.weight"].rows, 12)
        with self.assertRaises(InvalidRequest):
            calibrate(source, DOCS, options=ModelOptions(latent_cache=True))

    def test_limits_and_unobserved_channels(self):
        for field in ("chunk", "cache_bytes", "tokens", "moment_bytes", "documents"):
            with self.assertRaises(InvalidRequest):
                replace(self.limits, **{field: 0})
        for docs in ((), [()], [[-1]], [[True]], [[24]], None, "text"):
            with self.subTest(docs=docs), self.assertRaises(InvalidRequest):
                calibrate(self.source, docs)
        for names in ([], [GATE, GATE], ["model.norm.weight"], [HEAD, 4]):
            with self.assertRaises(InvalidRequest):
                calibrate(self.source, DOCS, names=names)
        for limits in (SamplingLimits(documents=1), SamplingLimits(cache_bytes=1), SamplingLimits(moment_bytes=191)):
            with self.assertRaises(ResourceLimit):
                calibrate(self.source, DOCS, names=[QUERY], limits=limits)
        with self.assertRaises(InvalidRequest):
            calibrate(self.source, DOCS, limits=SamplingLimits(tokens=5))
        moments = Moments(3, np.zeros(2), np.zeros(2))
        self.assertFalse(moments.seen)
        with self.assertRaises(InvalidRequest):
            moments.energy()
        for size, square, maximum in ((0, [3], [2]), (1, [1], [2]), (3, [-1], [0]), (3, [0], [np.inf])):
            with self.assertRaises(InvalidRequest):
                Moments(size, np.array(square, float), np.array(maximum, float))
        with self.assertRaises(InvalidRequest):
            Sample("bad", 1, 1)

    def test_no_implicit_energy_substitution(self):
        profile = calibrate(self.source, DOCS, names=[QUERY])
        sample = Sample("a" * 64, np.int64(3), np.int64(12))
        self.assertEqual(json.loads(json.dumps(replace(profile, samples=(sample,)).describe()))["tokens"], 12)
        with self.assertRaisesRegex(InvalidRequest, "immutable"):
            replace(profile, observations=([QUERY, profile.projections[QUERY]],))
        self.assertEqual(len(preview(self.source, self.recipe).selected), 14)
        for extra in ({"missing": "uniform"}, {"energy": {}}, {"missing": "ignore"}):
            with self.assertRaises(InvalidRequest):
                convert(self.source, self.target, self.recipe, calibration=profile, **extra)
        with self.assertRaises(InvalidRequest):
            convert(self.source, self.target, self.recipe, missing="uniform")
        self.assertFalse(self.target.exists())
