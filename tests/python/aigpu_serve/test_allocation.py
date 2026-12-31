# SPDX-License-Identifier: Apache-2.0
"""Whole-checkpoint Pareto allocation, verification, replay and limits."""

from dataclasses import replace
from itertools import combinations
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import numpy as np

from aigpu_serve.errors import InvalidModel, InvalidRequest, ResourceLimit
from aigpu_serve.parameters import SafeWeights, Storage
from aigpu_serve.quantize import (Conversion, Recipe, SearchLimits, calibrate, encode, preview, survey)

from model_fixture import base, export


QUERY = "model.layers.0.self_attn.q_proj.weight"
GATE = "model.layers.0.mlp.gate_proj.weight"


class CheckpointAllocation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.root / "source"
        self.target = self.root / "target"
        self.config = base(num_hidden_layers=1, num_attention_heads=2, hidden_size=16, vocab_size=23,
                           intermediate_size=32)
        self.saved, self.arrays = export(self.source, self.config, max_shard_bytes=4096)
        self.recipe = Recipe(bits=3, group_size=8, clip_steps=1)
        self.storage = Storage(chunk_bytes=128, cache_bytes=0)
        self.docs = [[1, 6, 21], [1, 7, 5, 8]]

    def check_no_output(self):
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.root.glob(".aigpu-pack-*")))

    def test_brute_force_weight_bytes_and_objective(self):
        measured = survey(self.source, self.recipe, storage=self.storage)
        self.check_no_output()
        full = preview(self.source, self.recipe, storage=self.storage)
        self.assertEqual(measured.minimum_bytes, full.output_bytes)
        options = [(item.name, self.arrays[item.name].nbytes - self.recipe.byte_count(*self.arrays[item.name].shape),
                    encode(self.arrays[item.name], self.recipe).error.squared)
                   for item in full.selected]
        self.assertEqual(len(options), 7)
        for ratio in (.1, .3, .5, .75, 1):
            saving = int(measured.curve.max_savings * ratio)
            expected = min((math.fsum(x[2] for x in combo), -sum(x[1] for x in combo), {x[0] for x in combo})
                           for count in range(1, 8) for combo in combinations(options, count)
                           if sum(x[1] for x in combo) >= saving)
            plan = measured.allocate(measured.source_bytes - saving)
            self.assertAlmostEqual(plan.penalty, expected[0], places=12)
            self.assertEqual(plan.output_bytes, measured.source_bytes + expected[1])
            self.assertEqual(set(plan.options.only), expected[2])
            self.assertEqual(plan.describe()["unused_bytes"], plan.budget - plan.output_bytes)
        with self.assertRaises(ResourceLimit):
            measured.allocate(measured.minimum_bytes - 1)
        with self.assertRaises(InvalidRequest):
            measured.allocate(measured.source_bytes)

    def test_calibrated_fit_replay_and_dense_preservation(self):
        recipe = replace(self.recipe, reorder=True)
        calibration = calibrate(self.source, self.docs, storage=self.storage)
        measured = survey(self.source, recipe, storage=self.storage, calibration=calibration)
        expected = []
        for candidate in measured.estimates:
            if candidate.retained:
                continue
            matrix = self.arrays[candidate.name]
            energy = calibration.projections[candidate.name].energy()
            decoded = encode(matrix, recipe, energy=energy).decode()
            local = float(np.sum((matrix.astype(float) - decoded) ** 2 * energy))
            self.assertAlmostEqual(local, candidate.penalty, places=12)
            expected.append(candidate)
        self.assertEqual(len(expected), 7)
        choice = measured.allocate(measured.source_bytes - measured.curve.max_savings // 2)
        self.assertGreater(len(choice.options.only), 0)
        self.assertLess(len(choice.options.only), 7)
        published = choice.publish(self.source, self.target)
        self.assertEqual(published.layout.output_bytes, choice.output_bytes)
        self.assertEqual({report.name: report for report in choice.measurements},
                         {report.name: report for report in published.reports})
        published.verify()
        with SafeWeights.open(self.target) as output:
            self.assertEqual(set(output.packed_names), set(choice.options.only))
            for key in self.arrays.keys() - set(output.packed_names):
                np.testing.assert_array_equal(output.get(key), self.arrays[key])

    def test_shard_constraint_can_require_packing(self):
        policy = Conversion(max_shard_bytes=1600)
        measured = survey(self.source, self.recipe, options=policy)
        forced = {item.name for item in measured.estimates if item.required}
        self.assertEqual(len(forced), 3)
        self.assertIn(GATE, forced)
        selected = measured.allocate(measured.source_bytes - 1)
        self.assertEqual(set(selected.options.only), forced)
        self.assertGreater(len(selected.publish(self.source, self.target).weights.shards), 1)
        with self.assertRaises(ResourceLimit):
            survey(self.source, self.recipe, options=replace(policy, max_error=0.))
        with self.assertRaises(ResourceLimit):
            survey(self.source, self.recipe, options=replace(policy, exclude=(GATE,)))
        with self.assertRaises(ResourceLimit):
            survey(self.source, self.recipe, options=replace(policy, max_shard_bytes=128))

    def test_tensor_inventory_and_count_bounds(self):
        names = len(self.arrays)
        storage = replace(self.storage, tensor_limit=names + 4)
        measured = survey(self.source, self.recipe, storage=storage)
        self.assertEqual(measured.curve.max_count, 2)
        choice = measured.allocate(measured.minimum_bytes)
        result = choice.publish(self.source, self.target)
        self.assertEqual(len(result.layout.selected), 2)
        self.assertEqual(len(result.layout.components), names + 4)
        with self.assertRaises(ResourceLimit):
            survey(self.source, self.recipe, storage=replace(self.storage, tensor_limit=names + 1))
        one = survey(self.source, self.recipe, max_count=1)
        self.assertEqual(one.curve.max_count, 1)
        self.assertGreater(one.minimum_bytes, measured.minimum_bytes)

    def test_rejection_and_exclusions(self):
        policy = Conversion(include_head=True, exclude=(QUERY,), max_rms=0.)
        blocked = survey(self.source, self.recipe, options=policy)
        self.assertEqual(blocked.source_bytes, blocked.minimum_bytes)
        self.assertEqual(blocked.describe()["eligible"], 0)
        reasons = {item.name: item.retained for item in blocked.estimates}
        self.assertIn("RMS", reasons[GATE])
        self.assertEqual(reasons[QUERY], "excluded by name")
        with self.assertRaises(ResourceLimit):
            blocked.allocate(blocked.source_bytes - 1)
        accepted = survey(self.source, self.recipe, options=replace(policy, max_rms=None))
        self.assertIn("lm_head.weight", accepted.allocate(accepted.minimum_bytes).options.only)
        self.assertNotIn(QUERY, accepted.allocate(accepted.minimum_bytes).options.only)
        self.assertEqual(len(accepted.describe(details=True)["estimates"]), len(reasons))

    def test_source_change_and_fit_change_cannot_publish(self):
        measured = survey(self.source, self.recipe)
        choice = measured.allocate(measured.minimum_bytes)
        changed = self.root / "other"
        export(changed, self.config, seed=51, max_shard_bytes=4096)
        with self.assertRaises(InvalidModel):
            choice.publish(changed, self.target)
        self.check_no_output()
        old, *rest = choice.measurements
        invalid = replace(old, decoded_sha256="0" * 64)
        for damaged in (replace(choice, measurements=(invalid, *rest)),
                        replace(choice, measurements=(old, old, *rest)), replace(choice, budget=1)):
            with self.assertRaises(InvalidModel):
                damaged.publish(self.source, self.target)
            self.check_no_output()
        same = self.root / "resharded"
        export(same, self.config, max_shard_bytes=19000)
        choice.publish(same, self.target).verify()

    def test_shard_count_checked_before_writing(self):
        dense = self.root / "single"
        export(dense, self.config, max_shard_bytes=20000)
        limits = replace(self.storage.limits(), max_shards=1)
        policy = Conversion(max_shard_bytes=1600)
        with patch.object(Storage, "limits", return_value=limits):
            with self.subTest("all projections"), self.assertRaises(ResourceLimit):
                preview(dense, self.recipe, storage=self.storage, options=policy)
            with self.subTest("minimum payload"), self.assertRaises(ResourceLimit):
                survey(dense, self.recipe, storage=self.storage, options=policy)
            with self.subTest("selected projection list"):
                feasible = replace(policy, max_shard_bytes=5800)
                measured = survey(dense, self.recipe, storage=self.storage, options=feasible)
                loose = measured.allocate(measured.source_bytes - 1)
                self.assertLessEqual(loose.output_bytes, 5800)
                self.assertEqual(loose.shards, 1)
                tight = measured.allocate(measured.minimum_bytes)
                self.assertEqual(len(tight.publish(dense, self.target).weights.shards), 1)

    def test_configuration_checks(self):
        for args in ({"recipe": None}, {"recipe": replace(self.recipe, reorder=True)},
                     {"options": Conversion(allow_growth=True)}, {"options": Conversion(only=(GATE,))},
                     {"calibration": 4}, {"missing": "uniform"}, {"limits": None}, {"max_count": False}):
            with self.assertRaises(InvalidRequest):
                survey(self.source, **args)
        with self.assertRaises(ResourceLimit):
            survey(self.source, self.recipe, limits=SearchLimits(items=1))
        with self.assertRaises(ResourceLimit):
            survey(self.source, self.recipe, limits=SearchLimits(transitions=1))
        self.check_no_output()
