# SPDX-License-Identifier: Apache-2.0
"""Offline affine coding, deterministic candidate selection and word-level round trips."""

from dataclasses import replace
from itertools import product
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_serve import InvalidRequest, NumericalError, Storage
from aigpu_serve.lowbit import Packing
from aigpu_serve.parameters import SafeWeights
from aigpu_serve.quantize import Error, Recipe, encode
from aigpu_serve.quantize.encode import fields, gemm_words

from awq_fixture import pack
from model_fixture import arrays, base
from packed_fixture import pack_codes, tensor, write
from aigpu_serve import ModelConfig


def scalar_loss(row, energy, recipe):
    """Enumerate the unrefined search in scalar arithmetic."""
    lo, hi = min(0., min(row)), max(0., max(row))
    best = math.inf
    for step in range(recipe.clip_steps + 1):
        retained = 1. - (1. - recipe.min_range) * step / max(recipe.clip_steps, 1)
        raw = (hi - lo) / recipe.maximum if hi != lo else 1.
        scale = float(np.float16(raw * retained))
        for offset in range(-recipe.zero_radius, recipe.zero_radius + 1):
            origin = round(-lo * retained / scale) + offset
            zero = min(recipe.maximum, max(recipe.minimum_zero, origin))
            loss = 0.
            for value, cost in zip(row, energy):
                code = max(0, min(recipe.maximum, round(value / scale) + zero))
                residual = value - float(np.float32((code - zero) * scale))
                loss += residual * residual * cost
            best = min(best, loss)
    return best


class AffineCompression(unittest.TestCase):
    def test_stream_words_compare_big_integer(self):
        rng = np.random.default_rng(9)
        for bits in (2, 3, 4, 8):
            for width in range(1, 101):
                raw = rng.integers(1 << bits, size=(3, width), dtype=np.uint8)
                packed = fields(raw, bits)
                self.assertEqual(packed.dtype, np.dtype("<i4"))
                np.testing.assert_array_equal(packed, pack_codes(raw, bits))
                if bits == 4 and width % 8 == 0:
                    np.testing.assert_array_equal(gemm_words(raw), pack(raw))

    def test_scalar_candidate_minimum(self):
        rng = np.random.default_rng(729)
        energy = np.array([1., 0., .5, .125, .25, 1., .125])
        x = rng.normal(size=(41, 7)).astype(np.float32)
        x[0] = x[1, 0]
        x[1] = -2.
        x[2] = 0.
        for fmt, bits in product(("gptq", "gptq_v2"), (2, 3, 4, 8)):
            policy = Recipe(format=fmt, bits=bits, group_size=-1, min_range=.75,
                            clip_steps=8, zero_radius=2, refinements=0)
            expected = np.array([scalar_loss(row.tolist(), energy.tolist(), policy) for row in x])
            result = encode(x, policy, energy=energy)
            actual = ((x.astype(float) - result.decode()) ** 2 * energy).sum(axis=1)
            np.testing.assert_allclose(actual, expected, atol=1.e-14, rtol=1.e-14)
            self.assertAlmostEqual(result.error.weighted, expected.sum(), places=12)
            refined = encode(x, replace(policy, refinements=5), energy=energy)
            residual = ((x.astype(float) - refined.decode()) ** 2 * energy).sum(axis=1)
            self.assertTrue(np.all(residual <= actual))
            self.assertLess(refined.error.weighted, result.error.weighted)

    def test_extreme_finite_values(self):
        largest = np.finfo(np.float32).max
        smallest = np.finfo(np.float32).smallest_subnormal
        x = np.array([[0, smallest, -smallest, smallest], [-largest, 0, largest, largest],
                      [1, 1, 1, 1], [0, 0, 0, 0]], dtype=np.float32)
        for dtype, centered in product(("F32", "F16"), (True, False)):
            policy = Recipe(bits=8, scale_type=dtype, group_size=3, symmetric=centered)
            result = encode(x, policy)
            if centered:
                np.testing.assert_array_equal(result.zeros, 128)
            self.assertEqual(result.scales.dtype, np.float16 if dtype == "F16" else np.float32)
            self.assertTrue(np.all(result.scales > 0))
            self.assertTrue(np.all(np.isfinite(result.decode())))
            self.assertTrue(all(math.isfinite(x) for x in result.error.describe().values()))
            np.testing.assert_array_equal(result.decode()[-1], 0.)

    def test_salient_channels_change_fit(self):
        data = np.array([[.125, .25, .375, -8., 11.]], np.float32)
        recipe = Recipe(bits=2, group_size=-1, min_range=.01, clip_steps=60)
        energy = np.array([5, 10, 5, 0, 0], np.float32)
        ordinary = encode(data, recipe)
        measured = encode(data, recipe, energy=energy)
        a = np.sum(np.square(ordinary.decode() - data) * energy)
        b = np.sum(np.square(measured.decode() - data) * energy)
        self.assertLess(b, a)
        np.testing.assert_array_equal(measured.codes, encode(data, recipe, energy=energy * 4).codes)

    def test_group_order_and_output_splits(self):
        values = np.random.default_rng(77).normal(size=(40, 13)).astype(np.float32)
        energy = np.array([0, 0, 10, 2, 1, 1, 10, 0, 2, 0, 6, 2, 0], np.float64)
        recipe = Recipe(bits=3, group_size=4, reorder=True)
        full = encode(values, recipe, energy=energy)
        np.testing.assert_array_equal(full.group_index, [2, 2, 0, 0, 1, 1, 0, 2, 1, 2, 0, 1, 3])
        error = Error.zero()
        for start, stop in ((0, 1), (1, 17), (17, 40)):
            tile = encode(values[start:stop], recipe, energy=energy)
            np.testing.assert_array_equal(tile.group_index, full.group_index)
            np.testing.assert_array_equal(tile.codes, full.codes[start:stop])
            np.testing.assert_array_equal(tile.decode(), full.decode()[start:stop])
            error += tile.error
        self.assertAlmostEqual(error.rms, full.error.rms)
        self.assertAlmostEqual(error.weighted_rms, full.error.weighted_rms)
        self.assertEqual(error.maximum, full.error.maximum)
        self.assertEqual(error.elements, values.size)
        self.assertEqual(Error.zero().weighted_rms, 0.)

    def test_original_energy_ranks_and_small_local_groups(self):
        recipe = Recipe(group_size=2, reorder=True)
        diagonal = np.array([0., 1.e-300, 1.e300])
        sample = np.ones((1, 3), np.float32)
        result = encode(sample, recipe, energy=diagonal)
        np.testing.assert_array_equal(result.group_index, [1, 0, 0])
        # The entire second group vanishes under global normalization.
        # Its optimum must still use its own nonzero channel energies.
        policy = Recipe(bits=2, group_size=2, min_range=.01, clip_steps=100)
        sample = np.array([[1., 2., .125, -8.]], dtype=np.float32)
        energy = np.array([1.e300, 1.e300, 1.e-300, 0.])
        actual = encode(sample, policy, energy=energy)
        reference = encode(sample[:, 2:], policy, energy=np.array([1., 0.]))
        np.testing.assert_array_equal(actual.decode()[:, 2:], reference.decode())

    def test_project_back_into_checkpoint(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        raw = base(hidden_size=32, num_attention_heads=4, intermediate_size=32, num_hidden_layers=1)
        dense = arrays(ModelConfig.from_dict(raw))
        prefix = "model.layers.0.self_attn.q_proj."
        name = prefix + "weight"
        matrix = dense.pop(name)
        cpu = {k: tensor(x) for k, x in dense.items()}
        energy = np.linspace(.1, 1., matrix.shape[1])
        recipes = [Recipe(bits=b, group_size=13, format=f, reorder=r)
                   for b, f, r in product((2, 3, 4, 8), ("gptq_v2", "gptq"), (True, False))]
        recipes.append(Recipe(format="awq_gemm", group_size=8, scale_type="F32"))
        for i, recipe in enumerate(recipes):
            with self.subTest(recipe=recipe):
                payload = encode(matrix, recipe, energy=energy)
                physical = payload.physical(prefix)
                self.assertEqual(sum(x.nbytes for x in physical.values()), recipe.byte_count(*matrix.shape))
                self.assertTrue(all(x.flags.c_contiguous for x in physical.values()))
                parts = {**cpu, **{k: tensor(x) for k, x in physical.items()}}
                raw["quantization_config"] = recipe.metadata()
                self.assertEqual(Packing.parse(raw), recipe.packing)
                path = root / str(i)
                write(path, raw, parts, shard=4096)
                with SafeWeights.open(path, storage=Storage(chunk_bytes=256)) as weights:
                    value = np.concatenate([v for _, v in weights.tiles(name)])
                    np.testing.assert_array_equal(value, payload.decode())
                    self.assertLessEqual(weights.stats().largest_read, 256)

    def test_reject_policy_and_malformed_inputs(self):
        for option in ({"bits": True}, {"bits": 1}, {"group_size": 0}, {"min_range": np.inf},
                       {"clip_steps": -1}, {"scale_type": "I32"}, {"reorder": "false"},
                       {"format": "awq_gemm", "reorder": True},
                       {"format": "awq_gemm", "bits": 3}, {"format": "awq_gemm", "symmetric": True}):
            with self.subTest(options=option), self.assertRaises(InvalidRequest):
                Recipe(**option)
        for x in ([], np.ones((2, 2)), np.ones(2, np.float32), np.empty((0, 2), np.float32)):
            with self.assertRaises(InvalidRequest):
                encode(x)
        with self.assertRaises(NumericalError):
            encode(np.full((1, 2), np.inf, np.float32))
        value = np.ones((3, 4), np.float32)
        for energies in (np.zeros(4), np.ones(5), np.ones(4, np.int32), -np.ones(4),
                         np.full(4, np.nan), None):
            with self.assertRaises(InvalidRequest):
                encode(value, Recipe(reorder=True), energy=energies)
        with self.assertRaises(InvalidRequest):
            encode(value, Recipe(format="awq_gemm"))
        with self.assertRaises(InvalidRequest):
            encode(value).physical("bad-prefix")
