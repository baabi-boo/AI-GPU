# SPDX-License-Identifier: Apache-2.0
"""Independent enumeration of owner boundaries and hardware-free planning."""

from dataclasses import replace
import json
import os
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_ccl import owner, rankbench as b, rankplan
from aigpu_ccl.rankbench import delivery
from bench_case import CORPUS, STUDY


class Configuration(unittest.TestCase):
    def test_portable_settings(self):
        original = b.record(STUDY)
        self.assertTrue(all("scoring" not in item for item in original["phases"]))
        current = b.plan(STUDY, CORPUS)
        self.assertTrue(all("scoring" not in p for p in current.as_dict()["phases"]))
        selected = original["phases"]
        selected[0]["scoring"] = {"backend": "host", "limits": {"products": 512}}
        selected[1]["scoring"] = {"backend": "simx", "block_threads": 8, "fit": True}
        study = b.parse(json.dumps(original))
        self.assertEqual(study.phases[0].scoring.limits, owner.Limits(device_bytes=0, products=512))
        self.assertEqual(study.phases[1].scoring, b.Scoring("simx", block_threads=8, fit=True))
        self.assertIsNone(study.phases[2].scoring)
        self.assertEqual(b.parse(b.serialize(study)), study)
        with patch.dict(os.environ, clear=True):
            plan = b.plan(study, CORPUS)
            optimized = rankplan.plan(study, CORPUS)
        for before, after, proposed in zip(current.phases, plan.phases, optimized.proposed.phases):
            self.assertEqual(before.owners, after.owners)
            self.assertEqual(study.phases[before.ordinal].scoring, proposed.scoring)
        self.assertEqual(plan.trainer_id, current.trainer_id)
        self.assertEqual(plan.corpus_id, current.corpus_id)
        self.assertEqual(plan.next_update, optimized.prediction.next_update)

    def test_invalid_policies(self):
        for policy in (
                None, "host", {}, {"backend": "auto"}, {"backend": "host", "verify": 1},
                {"backend": "host", "block_threads": 2}, {"backend": "simx", "fit": 0},
                {"backend": "simx", "block_threads": 1025}, {"backend": "host", "library": "file"},
                {"backend": "simx", "limits": {"device_bytes": 0}},
                {"backend": "host", "limits": {"device_bytes": 1}},
                {"backend": "host", "limits": {"limit": 23}},
                {"backend": "host", "limits": None}):
            source = b.record(STUDY)
            source["phases"][0]["scoring"] = policy
            with self.subTest(policy=policy), self.assertRaises((TypeError, ValueError)):
                b.parse(json.dumps(source))
        with self.assertRaises(TypeError):
            b.Phase(1, 2, scoring="host")
        with self.assertRaises(TypeError):
            b.Scoring("host", limits=b.Limits())
        policy = b.Scoring("simx", block_threads=np.int32(5))
        self.assertIs(type(policy.block_threads), int)

    def test_installations(self):
        zeros = "0" * 64
        good = delivery.Installation("host", 1, 1, zeros, 0, None)
        for settings in ({"backend": "simx"}, {"backend": "other"}, {"abi": 2}, {"abi": True},
                         {"library_sha256": "e" * 63}, {"library_bytes": 0},
                         {"image_bytes": 1}, {"image_sha256": zeros}):
            with self.subTest(changes=settings), self.assertRaises((TypeError, ValueError)):
                replace(good, **settings)
        device = delivery.Installation("simx", 1, 42, zeros, 3, zeros)
        with self.assertRaises(ValueError):
            replace(device, image_sha256=None)


class Envelope(unittest.TestCase):
    def sample(self, fit):
        return replace(STUDY, phases=(
            b.Phase(4, 7, (1, 5, 0, 9), (1, 2, 3, 0),
                    scoring=b.Scoring("simx", fit=fit, verify=True, block_threads=3)),
            b.Phase(2, 0, scoring=b.Scoring("host"))))

    def test_counts(self):
        for cursor in (0, 1, 2, 47):
            for fit in (True, False):
                study = self.sample(fit)
                stage, probe = b.plan(study, CORPUS, updates=cursor).phases
                self.assertEqual(list(dict(stage.scoring.stages())), ["before", "train", "after"])
                self.assertEqual(list(dict(probe.scoring.stages())), ["before"])
                self.assertFalse(probe.scoring.training)
                trainer = study.trainer(CORPUS)
                validation = [3, 1]
                train = [trainer.schedule.window(i).size for i in range(cursor, cursor + 7)]
                self.assertEqual(stage.training_targets, sum(train))
                for name, owners in stage.scoring.stages():
                    depth = 3 if name == "train" else 6
                    batches = train if name == "train" else validation
                    for rank, demand in enumerate(owners):
                        with self.subTest(rank=rank, fit=fit, cursor=cursor, stage=name):
                            start, end = trainer.table.interval(rank)
                            rows = end - start
                            capacity = min(depth, len([i for i in range(start, end) if i != 0]))
                            self.assertEqual((demand.samples, demand.queries), (len(batches), sum(batches)))
                            self.assertEqual(demand.pairs, sum(batches) * capacity)
                            self.assertEqual(demand.positions, sum(batches) * rows)
                            if not capacity:
                                self.assertEqual(demand.active, 0)
                                for key in ("pushes", "launches", "issued_threads", "host_peak",
                                            "device_peak", "upload_bytes"):
                                    self.assertEqual(getattr(demand, key), b.Interval(0, 0))
                                continue
                            pushes = len(range(0, rows, 5))
                            self.assertEqual(demand.launches, demand.pushes)
                            self.assertEqual(demand.pushes, b.Interval(pushes, rows if fit else pushes)
                                             .scale(len(batches)))
                            issued = sum(3 * len(range(0, q, 3)) for q in batches)
                            self.assertEqual(demand.issued_threads.low, pushes * issued)
                            self.assertEqual(demand.issued_threads.high, (rows if fit else pushes) * issued)
                            minimum = sum(batches)
                            maximum = minimum * (4 if name == "train" else 3)
                            self.assertEqual(demand.exclusions, b.Interval(minimum, maximum))
                            transfers = sum(4 * (q * 7 + q + rows * 7) + q * 40 for q in batches)
                            self.assertEqual(demand.upload_bytes.low, transfers)
                            self.assertEqual(demand.upload(maximum), transfers + 4 * (maximum - minimum))
                            self.assertEqual(demand.download_bytes, sum(batches) * (40 + 16 * capacity))
                for item in probe.scoring.validation:
                    self.assertEqual(item.device_peak.high, 0)
                    self.assertEqual(item.upload(item.exclusions.low), 0)

    def test_peak_against_real_host(self):
        policy = b.Scoring("host")
        study = replace(STUDY, phases=(b.Phase(2, 5, scoring=policy),))
        stage, = b.plan(study, CORPUS).phases
        with owner.Engine.host(os.environ["AIGPU_OWNER_LIBRARY"]) as engine:
            for name, demands in stage.scoring.stages():
                for interval, demand in zip(stage.owners, demands):
                    needs, largest = [], []
                    training = name == "train"
                    queries = (1, 4) if training else (1, 3)
                    for q in queries:
                        for exclusions in range(q, q * (4 if training else 3) + 1):
                            shape = owner.Shape(15, interval.start, demand.rows, 7, q,
                                                3 if training else 6, 5, padding=0, exclusions=exclusions)
                            required = engine.estimate(shape).host_bytes
                            needs.append(required)
                            if q == max(queries):
                                largest.append(required)
                    self.assertEqual(demand.host_peak.high, max(needs))
                    self.assertEqual(demand.host_peak.low, min(largest))

    def test_fixed_admission(self):
        study = self.sample(False)
        details = b.plan(study, CORPUS).phases[0].scoring
        required = [(name, max(getattr(item, name).low for _, owners in details.stages() for item in owners))
                    for name in ("device_peak", "host_peak")]
        for key, value in required:
            original, probe = study.phases
            limit = key.replace("peak", "bytes")
            with self.assertRaisesRegex(ValueError, "validation|training"):
                policy = b.Scoring("simx", limits=owner.Limits(**{limit: value - 1}))
                b.plan(replace(study, phases=(replace(original, scoring=policy), probe)), CORPUS)
            accepted = b.Scoring("simx", limits=owner.Limits(**{limit: value}))
            b.plan(replace(study, phases=(replace(original, scoring=accepted), probe)), CORPUS)
        with self.assertRaisesRegex(ValueError, "product limit"):
            policy = b.Scoring("simx", limits=owner.Limits(products=4 * 9 * 7 - 1))
            b.plan(replace(study, phases=(replace(original, scoring=policy),)), CORPUS)

    def test_no_history_mask(self):
        policy = self.sample(False)
        context = replace(policy.objective.context, exclude_seen=False)
        study = replace(policy, objective=replace(policy.objective, context=context))
        phase = b.plan(study, CORPUS).phases[0]
        for details in phase.scoring.training:
            self.assertEqual(details.exclusions, b.Interval(details.queries, details.queries))
        for details in phase.scoring.validation:
            self.assertEqual(details.exclusions, b.Interval(0, 0))

    def test_owner_bound_survives_rebalance(self):
        per_owner = 8 * 7 * 4
        policy = b.Scoring("host", limits=owner.Limits(device_bytes=0, products=per_owner))
        study = replace(STUDY, phases=(b.Phase(2, 3, scoring=policy),))
        skew = rankplan.Policy(workers=((rankplan.Worker(rate=1000), rankplan.Worker(rate=1)),))
        solution = rankplan.plan(study, CORPUS, policy=skew)
        for owner_info in solution.phases[0].after.owners:
            self.assertEqual(owner_info.capacity, 8)
            self.assertLessEqual(owner_info.rows, owner_info.capacity)
        with self.assertRaises(ValueError):
            b.Interval(2, 1)
