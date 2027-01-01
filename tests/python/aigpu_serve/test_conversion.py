# SPDX-License-Identifier: Apache-2.0
"""Bounded conversion, retained tensor identity and publication failures."""

from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import numpy as np

from aigpu_sdk.weights import CheckpointError, WeightStore, open_weights
from aigpu_serve import Decoder, InvalidModel, InvalidRequest, ResourceLimit, Storage
from aigpu_serve.parameters import SafeWeights
from aigpu_serve.quantize import Conversion, Published, Recipe, convert, encode, preview
from aigpu_serve.quantize.spool import Writer

from model_fixture import base, export


PREFIX = "model.layers.0."
GATE = PREFIX + "mlp.gate_proj.weight"
QUERY = PREFIX + "self_attn.q_proj.weight"
HEAD = "lm_head.weight"
RECIPE = Recipe(group_size=8, clip_steps=1, refinements=1)


class ConvertModel(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.tmp / "dense"
        self.target = self.tmp / "packed"
        self.config = base(hidden_size=16, intermediate_size=24, vocab_size=32,
                           num_attention_heads=2, num_hidden_layers=1)
        self.original, self.dense = export(self.source, self.config, max_shard_bytes=2048)
        self.options = Conversion(max_shard_bytes=2048)
        self.storage = Storage(chunk_bytes=768)

    def assert_unpublished(self):
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.tmp.glob(".aigpu-pack-*")), [])
        self.original.verify()

    def test_preview_avoids_reading_weights(self):
        with patch.object(WeightStore, "array", side_effect=AssertionError("read weights")), \
                patch.object(WeightStore, "chunks", side_effect=AssertionError("copied payload")):
            expected = preview(self.source, RECIPE, options=self.options, storage=self.storage)
        self.assertEqual(expected.source_bytes, sum(t.nbytes for t in self.dense.values()))
        self.assertEqual(len(expected.selected), 7)
        self.assertEqual(expected.describe()["scratch_and_output_bytes"], expected.output_bytes * 2)
        self.assertEqual(next(c for c in expected.selections if c.name == GATE).tile_rows, 8)
        self.assertEqual(next(c for c in expected.selections if c.name == HEAD).reason, "retained output head")
        self.assert_unpublished()

    def test_all_formats_and_tile_bytes(self):
        for fmt in ("gptq", "gptq_v2", "awq_gemm"):
            recipe = replace(RECIPE, format=fmt)
            path = self.tmp / fmt
            result = convert(self.source, path, recipe, options=self.options, storage=self.storage)
            self.assertEqual(result.layout, preview(self.source, recipe, options=self.options, storage=self.storage))
            self.assertEqual(result.weights.path, path)
            self.assertEqual(len(result.reports), 7)
            self.assertGreater(len(result.weights.shards), 1)
            self.assertLessEqual(result.verify().largest_read, 768)
            self.assertEqual(result.describe()["layout"]["packed_projections"], 7)
            self.assertEqual(next(r for r in result.reports if r.name == GATE).tiles, 3)
            with open_weights(path) as store:
                self.assertEqual(result.layout.output_bytes, store.nbytes)
                keys = {c.name for c in result.layout.components}
                self.assertEqual(keys, set(store.keys()))
                for report in result.reports:
                    values = encode(self.dense[report.name], recipe)
                    expected = values.physical(report.name.removesuffix("weight"))
                    for key, value in expected.items():
                        np.testing.assert_array_equal(store.array(key), value)
                    self.assertAlmostEqual(report.error.rms, values.error.rms, places=12)
            with Decoder.open(path) as model:
                self.assertEqual(model.logits((2, 3, 4)).shape, (3, 32))

    def test_three_bit_tail_and_reordered_inputs(self):
        path = self.tmp / "wider"
        raw = {**self.config, "intermediate_size": 73}
        _, dense = export(path, raw, max_shard_bytes=8192)
        energy = {GATE: np.arange(16, dtype=np.float64)[::-1] ** 2}
        energy[GATE][[0, 13]] = energy[GATE][[13, 0]]
        recipe = replace(RECIPE, bits=3, reorder=True, group_size=5, scale_type="F32")
        options = Conversion(only=(GATE,), max_shard_bytes=8192)
        result = convert(path, self.target, recipe, options=options, energy=energy,
                         storage=Storage(chunk_bytes=2048))
        report, = result.reports
        self.assertTrue(report.calibrated)
        self.assertEqual(report.tiles, 3)
        self.assertEqual(result.layout.selected[0].tile_rows, 32)
        whole = encode(dense[GATE], recipe, energy=energy[GATE])
        with SafeWeights.open(self.target) as weights:
            np.testing.assert_array_equal(weights.get(GATE), whole.decode())
        self.assertAlmostEqual(report.error.weighted_rms, whole.error.weighted_rms, places=12)

    def test_preserved_bf16_and_explicit_head(self):
        path = self.tmp / "bf16"
        _, _ = export(path, self.config, precision="BF16", max_shard_bytes=4096)
        options = Conversion(only=(HEAD,), max_shard_bytes=1024)
        result = convert(path, self.target, RECIPE, options=options, storage=Storage(chunk_bytes=512))
        self.assertEqual(len(result.reports), 1)
        self.assertLess(result.layout.output_bytes, result.layout.source_bytes)
        with open_weights(self.target) as dest, open_weights(path) as src:
            for name in src:
                if name != HEAD:
                    self.assertEqual(dest.info(name).dtype, "BF16")
                    self.assertEqual(dest.sha256(name), src.sha256(name))
        with self.assertRaises(InvalidModel):
            preview(self.target)

    def test_eligibility_and_caps(self):
        plan = preview(self.source, RECIPE, options=Conversion(exclude=(QUERY,), include_head=True))
        self.assertIn(HEAD, [s.name for s in plan.selected])
        self.assertNotIn(QUERY, [s.name for s in plan.selected])
        for args in ({"only": (HEAD,), "exclude": (HEAD,)}, {"only": (QUERY, QUERY)},
                     {"max_error": -1}, {"exclude": HEAD}, {"max_rms": np.nan}):
            with self.subTest(args=args), self.assertRaises(InvalidRequest):
                Conversion(**args)
        for name in ("model.norm.weight", "missing.weight"):
            with self.assertRaisesRegex(InvalidRequest, "ineligible"):
                preview(self.source, RECIPE, options=Conversion(only=(name,)))
        # With partial words enabled, the largest decoded input row
        # (24 FP32 entries) is the minimum for this entire checkpoint.
        for storage in (Storage(chunk_bytes=95), Storage(tensor_limit=len(self.dense))):
            with self.assertRaises(ResourceLimit):
                preview(self.source, RECIPE, storage=storage)
        for budget in (96, 128):
            self.assertEqual(len(preview(self.source, RECIPE, storage=Storage(chunk_bytes=budget)).selected), 7)
        with self.assertRaisesRegex(ResourceLimit, "shard budget"):
            preview(self.source, RECIPE, options=Conversion(max_shard_bytes=1))
        oversized = replace(RECIPE, group_size=1, scale_type="F32")
        with self.assertRaisesRegex(InvalidRequest, "no projections"):
            preview(self.source, oversized)
        with self.assertRaisesRegex(InvalidRequest, "no byte saving"):
            preview(self.source, oversized, options=Conversion(only=(QUERY,)))
        with self.assertRaisesRegex(ResourceLimit, "payload"):
            preview(self.source, oversized, options=Conversion(allow_growth=True),
                    storage=Storage(payload_limit=plan.source_bytes))
        with self.assertRaises(InvalidRequest):
            preview(self.source, storage=Storage(strict=False))
        self.assert_unpublished()

    def test_skip_incompatible_awq_and_tied_head(self):
        path = self.tmp / "odd"
        _, _ = export(path, {**self.config, "intermediate_size": 25, "tie_word_embeddings": True},
                      max_shard_bytes=2048)
        recipe = replace(RECIPE, format="awq_gemm")
        result = convert(path, self.target, recipe, options=Conversion(include_head=True))
        with SafeWeights.open(self.target) as decoded:
            self.assertIn(QUERY, decoded.packed_names)
            self.assertNotIn(GATE, decoded.packed_names)
            self.assertNotIn(HEAD, decoded.packed_names)
            self.assertEqual(decoded.inventory.canonical(HEAD), "model.embed_tokens.weight")
        self.assertTrue(any(s.reason and "complete" in s.reason for s in result.layout.selections))
        for name in (GATE, HEAD):
            with self.assertRaises(InvalidRequest):
                preview(path, recipe, options=Conversion(only=(name,)))

    def test_failed_quality_or_energy_never_publishes(self):
        for options in (Conversion(max_error=0.), Conversion(max_rms=0.)):
            with self.assertRaisesRegex(InvalidModel, "exceeds"):
                convert(self.source, self.target, RECIPE, options=options)
            self.assert_unpublished()
        for energy in (None, {}, {QUERY: None}, {QUERY: np.ones(17)},
                       {HEAD: np.ones(16)}, {QUERY: np.full(16, np.nan)}):
            with self.assertRaises(InvalidRequest):
                convert(self.source, self.target, replace(RECIPE, reorder=True),
                        options=Conversion(only=(QUERY,)), energy=energy)
            self.assert_unpublished()

    def test_spool_corruption_rejected_by_independent_decode(self):
        original = Writer.finish

        def corrupt(writer):
            original(writer)
            part = writer.objects[QUERY.removesuffix("weight") + "qweight"]
            writer.stream.seek(part.offset)
            value = writer.stream.read(1)[0]
            writer.stream.seek(part.offset)
            writer.stream.write(bytes([value ^ 1]))

        with patch.object(Writer, "finish", corrupt), self.assertRaisesRegex(InvalidModel, "decoded bytes"):
            convert(self.source, self.target, RECIPE)
        self.assert_unpublished()

    def test_existing_output_and_late_failure(self):
        self.target.mkdir()
        with self.assertRaises(FileExistsError):
            convert(self.source, self.target, RECIPE)
        self.target.rmdir()
        with patch.object(Published, "verify", side_effect=OSError("read failed")), self.assertRaises(OSError):
            convert(self.source, self.target, RECIPE)
        self.assert_unpublished()

    def test_corrupted_retained_bytes_do_not_publish(self):
        original = Writer.finish

        def corrupt(writer):
            original(writer)
            part = writer.objects[HEAD]
            writer.stream.seek(part.offset)
            before = writer.stream.read(1)
            writer.stream.seek(part.offset)
            writer.stream.write(bytes([before[0] ^ 1]))

        with patch.object(Writer, "finish", corrupt), self.assertRaisesRegex(CheckpointError, "digest"):
            convert(self.source, self.target, RECIPE)
        self.assert_unpublished()

    def test_detect_modified_configuration_or_weights(self):
        result = convert(self.source, self.target, RECIPE)
        file = self.target / "config.json"
        data = file.read_bytes()
        raw = json.loads(data)
        raw["eos_token_id"] = 7
        file.write_text(json.dumps(raw))
        with self.assertRaisesRegex(InvalidModel, "configuration"):
            result.verify()
        file.write_bytes(data)
        shard = self.target / result.weights.shards[0].filename
        with shard.open("r+b") as stream:
            stream.seek(-1, 2)
            before = stream.read(1)
            stream.seek(-1, 2)
            stream.write(bytes([before[0] ^ 1]))
        with self.assertRaises(CheckpointError):
            result.verify()
