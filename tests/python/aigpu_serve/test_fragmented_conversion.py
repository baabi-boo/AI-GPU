# SPDX-License-Identifier: Apache-2.0
"""Repack whole words with a one-row decoded buffer and no change in physical bytes."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_sdk.weights import open_weights
from aigpu_serve import Storage
from aigpu_serve.quantize import Conversion, Recipe, convert

from model_fixture import base, export


GATE = "model.layers.0.mlp.gate_proj.weight"


class OutputFragments(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.root / "source"
        self.options = Conversion(only=(GATE,))
        self.recipe = Recipe(group_size=8, clip_steps=0, zero_radius=0, refinements=0)

    def compare(self, fmt, bits, width, height, sizes):
        source = self.source
        cfg = base(hidden_size=width, num_attention_heads=4, num_key_value_heads=2,
                   intermediate_size=height, num_hidden_layers=1)
        export(source, cfg, max_shard_bytes=65536)
        policy = replace(self.recipe, format=fmt, bits=bits, reorder=fmt != "awq_gemm")
        energy = {GATE: np.random.default_rng(472).random(width)}
        golden = convert(source, self.root / "whole", policy, options=self.options, energy=energy)
        digest = golden.reports[0].decoded_sha256
        for rows in sizes:
            path = self.root / f"rows-{rows}"
            storage = Storage(chunk_bytes=rows * width * 4, cache_bytes=0)
            result = convert(source, path, policy, options=self.options, storage=storage, energy=energy)
            self.assertLessEqual(result.verify().largest_read, storage.chunk_bytes)
            self.assertLessEqual(result.layout.selected[0].tile_rows, rows)
            self.assertEqual(result.weights.digests, golden.weights.digests)
            self.assertEqual(result.reports[0].decoded_sha256, digest)
            self.assertAlmostEqual(result.reports[0].error.rms, golden.reports[0].error.rms)
            with open_weights(path) as packed:
                self.assertEqual(packed.nbytes, golden.layout.output_bytes)

    def test_gptq_v2_three_bit_zero_crossings(self):
        self.compare("gptq_v2", 3, 72, 67, (1, 2, 3, 7, 10, 11, 13, 16, 21, 31, 32, 33))

    def test_legacy_two_bit(self):
        self.compare("gptq", 2, 48, 35, (1, 2, 5, 7, 13, 15))

    def test_four_bit(self):
        self.compare("gptq", 4, 40, 23, (1, 3, 5, 7))

    def test_eight_bit_partial_final_word(self):
        self.compare("gptq_v2", 8, 40, 19, (1, 2, 3))

    def test_interleaved_awq_fragments(self):
        self.compare("awq_gemm", 4, 40, 32, (1, 2, 3, 4, 5, 6, 7))
